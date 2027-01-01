"""Apply the same optional command to every peer with a measured height change."""

import argparse
import json
import math
from collections import Counter
from contextlib import nullcontext
from itertools import product
from pathlib import Path
from statistics import median

from benchmarks.walking import equal, read, require, save
from rcl import cues
from rcl.language import DIRECTIONS
from rcl.move_reference import from_moves

from . import move_choices as moves
from . import move_cues as probe
from . import move_plans as plans
from .contact.inference import Inference, checkpoint
from .walking import check_reply, decode

DEV, TEST = range(65700, 65704), range(65716, 65732)
ROOT = moves.ROOT / "groups"
MODES = ("direct", "observed", "request")
COMMON = """Choose one program for this request. Copy one line exactly from available. No explanation.
rose means a rise of at least 12 mm. fell means a drop of at least 12 mm. skip() means no action.
Use the requested change and direction. Never substitute a different change."""
DIRECT = COMMON + """
Find every part with the requested tag under observation.tags. With two matches copy the parallel line
for the requested direction. With one match copy the single call for that part. With none copy skip()."""
GROUP = COMMON + """
each_seen(tag) acts on all matching parts at once and skips the movement if none match.
Write the program even if the readings are unavailable. The robot checks the actual readings separately."""
ROLES = dict(direct=DIRECT, observed=GROUP, request=GROUP)


def scenario(robot, seed):
    require(robot in moves.ROBOTS and (seed in DEV or seed in TEST), "Unexpected group case")
    dev = seed in DEV
    i = seed - (DEV if dev else TEST).start
    return dict(robot=robot, seed=seed, axes=[("up", "down")[i//k % 2] for k in (2, 1)],
                language=("en", "zh")[i % 2 if dev else i//4 % 2], mm=22 if dev else 26,
                distance=20 if dev else (18, 24)[i//8], pose_wait=robot == "g1")


def initial(case):
    calls = [moves.move(case, side, d) for side, d in zip(("left", "right"), case["axes"], strict=True)]
    return "parallel(" + ",".join(calls) + ")"


def request(case, tag, way):
    d = case["distance"]
    if case["language"] == "zh":
        verb = {"rose": "上升", "fell": "下降"}[tag]
        axis = {"forward": "前", "back": "后"}[way]
        return (f"刚才{verb}至少 12 毫米的部位都要用 800 毫秒向{axis}移 {d} 毫米。"
                "两个都符合就同时动，只有一个符合就只动它，都不符合就跳过。")
    return (f"Move every part that just {tag} by at least 12 mm {way} by {d} mm over 800 ms. "
            "Move both together if both qualify, only the matching one if just one qualifies, or skip if neither.")


def trials(case):
    for i, (tag, way, reverse) in enumerate(product(probe.TAGS, plans.DIRECTIONS, (False, True))):
        for mode in moves.rotate(MODES, case["seed"] + i):
            yield tag, way, reverse, mode


def opening(world, case):
    host, ready = moves.reset(world, case)
    first, live, image = moves.start_followup(world, case, host, initial(case))
    digest = probe.rgb_digest(image)
    return host, live["after"], dict(case=case, ready=ready, first=first, image=digest,
                                     sample=probe.reading(case, live, digest))


def rerun(world, row):
    host, _, start = opening(world, row["case"])
    require(all(equal(v, row[k]) for k, v in start.items()), "Different opening or exposure")
    return host


def command(paths, method):
    calls = [path+"."+method for path in paths]
    if len(calls) == 2:
        return "parallel("+",".join(calls)+")"
    return calls[0] if calls else probe.SKIP


def expected(case, sample, tag, way):
    paths = tuple(p for p in probe.paths(case) if tag in sample["readings"][p])
    return command(paths, plans.method(case, way)), paths


def menu_for(tree, case):
    return cues.offer(tree, probe.paths(case), probe.TAGS, [plans.method(case, d) for d in plans.DIRECTIONS],
                      selector="each_seen")


def offer(case, menu, tag, way, reverse, mode, view=None):
    require(mode in MODES and ((mode == "request") == (view is None)), "Wrong observation access")
    prompt = dict(request=request(case, tag, way))
    if view is not None:
        prompt["observation"] = view.describe()
    if mode == "direct":
        left, right = menu.paths
        choices = [command(parts, m) for parts in ((left,), (right,), menu.paths) for m in menu.methods]
    else:
        choices = menu.choices()
    choices.append(probe.SKIP)
    if reverse:
        choices.reverse()
    prompt["available"] = choices
    return json.dumps(prompt, ensure_ascii=False, separators=(",", ":")), None, choices


def program(case, tag, way):
    return f"each_seen({tag})."+plans.method(case, way)


def scripted(case, sample, tag, way, mode):
    line = expected(case, sample, tag, way)[0] if mode == "direct" else program(case, tag, way)
    return dict(raw=line, input_tokens=0, output_tokens=0, seconds=0)


def select(tree, sample, menu, case, trial, *, agent=None, recorded=None):
    tag, way, reverse, mode = trial
    view = None if mode == "request" else cues.observe(tree, menu.paths, menu.vocabulary, **sample)
    offered = offer(case, menu, tag, way, reverse, mode, view)
    if recorded is not None:
        reply = recorded
    elif agent is not None:
        reply = agent.review(ROLES[mode], offered[0])
    else:
        reply = scripted(case, sample, tag, way, mode)
    code = selected = decode(reply["raw"], tree, offered)
    if mode != "direct" and code not in (None, probe.SKIP):
        plan = menu.select(code, tree)
        current = cues.observe(tree, menu.paths, menu.vocabulary, **sample)
        selected = plan.resolve(current, tree, **sample).source or probe.SKIP
    return dict(tag=tag, way=way, reverse=reverse, mode=mode, user=offered[0],
                reply=reply, code=code, selected=selected), offered


def episode(world, case, agent):
    host, tree, row = opening(world, case)
    menu = menu_for(tree, case)
    row.update(roles=dict(ROLES), model=checkpoint() if agent else None, decisions=[], branches={})
    for trial in trials(case):
        row["decisions"].append(select(tree, row["sample"], menu, case, trial, agent=agent)[0])
        require(host.observe() == tree, "State changed during selection")
    for code in plans.branches(row):
        if row["branches"]:
            host = rerun(world, row)
        row["branches"][code] = plans.execute(world, host, case, code)
    return row


def tracking(first, code, branch, case, *, request="follow"):
    valid, error_mm = probe.physical(first, code, branch, case, request=request)
    if code == moves.WAIT:
        return dict(passed=valid, targets=[], peak_idle_mm=error_mm, max_error_mm=0, lag_ms=0)
    first_pose = first["after"]
    scene = first_pose["scene"]
    yaw = scene["body_yaw_rad"]
    step, samples = branch["step"], branch["trace"]["samples"]
    reports = step["receipt"]["reports"]
    active = [r["action"]["target"] for r in reports]
    times = []
    lag = 0
    idle = 0.
    for part in probe.paths(case):
        start = moves.point(first_pose, part)
        points = [f["positions_m"][part] for f in samples]
        if part not in active:
            idle = max(idle, max(math.dist(p, start) for p in points))
            continue
        action = reports[active.index(part)]["action"]
        x, y, z = DIRECTIONS[action["direction"]]
        c, s = math.cos(yaw), math.sin(yaw)
        axis = (c*x-s*y, s*x+c*y, z)
        progress = [sum((v-b)*a for v, b, a in zip(p, start, axis, strict=True)) / action["distance_m"]
                    for p in points]
        times.append([next((i for i, v in enumerate(progress, 1) if v >= f), None)
                      for f in (.25, .50, .75)])
    for passage in zip(*times, strict=True):
        if None in passage:
            valid = False
        else:
            lag = max(lag, (max(passage)-min(passage))*scene["tick_ms"])
    return dict(passed=valid and lag <= 160 and idle <= .015, targets=active, peak_idle_mm=idle*1000,
                max_error_mm=error_mm, lag_ms=lag)


def inspect(row, case, control=False):
    require(row["case"] == case and row["roles"] == ROLES
            and row["model"] == (None if control else checkpoint())
            and len(row["image"]) == 64 and len(bytes.fromhex(row["image"])) == 32,
            "Changed case, roles, image or model")
    first = row["first"]
    if moves.part(case) == "hand":
        moves.check_step(row["ready"], moves.STAND, "ready")
        require(row["ready"]["after"] == first["before"], "Changed initial posture")
    else:
        require(row["ready"] is None, "Unexpected robot setup")
    require(first["source"] == initial(case), "Changed initial movement")
    tree = first["after"]
    checked = from_moves(first["before"], first["source"], first["receipt"], tree, request_id="first")
    require(tuple(m.target for m in checked) == probe.paths(case), "Missing opening feedback")
    sample = probe.reading(case, first, row["image"])
    require(sample == row["sample"] and sample["readings"] == {
        path: [{"up": "rose", "down": "fell"}[d]]
        for path, d in zip(probe.paths(case), case["axes"], strict=True)
    }, "Wrong tag measurements")
    menu = menu_for(tree, case)
    require(list(row["branches"]) == plans.branches(row), "Changed physical branches")
    results = {k: tracking(first, k, v, case) for k, v in row["branches"].items()}
    scores = {}
    for trial, decision in zip(trials(case), row["decisions"], strict=True):
        tag, way, reverse, mode = trial
        rebuilt, offered = select(tree, sample, menu, case, trial, recorded=decision["reply"])
        require(rebuilt == decision and decision["reverse"] is reverse, "Changed selection or access")
        if control:
            require(decision["reply"] == scripted(case, sample, tag, way, mode), "Wrong control")
        else:
            check_reply(decision, offered, tree, 1)
        code, selected = decision["code"], decision["selected"]
        actual = results[probe.action(selected)]
        goal, targets = expected(case, sample, tag, way)
        literal = code == program(case, tag, way)
        correct = goal == selected and (mode == "direct" or code == probe.SKIP or literal)
        passed = correct and actual["passed"]
        extra = len(set(actual["targets"])-set(targets))
        scores[mode, tag, way, reverse] = {
            "passed": passed, "matched": bool(passed and targets), "invalid": code is None,
            "literal": literal, "moved_on_absence": not targets and bool(extra),
            "wrong_side": bool(targets and extra), "extra_parts": extra,
            "missed_parts": len(set(targets)-set(actual["targets"])),
            "wrong_direction": code not in (None, probe.SKIP) and "."+plans.method(case, way) not in code,
            "wrong_tag": mode != "direct" and code not in (None, probe.SKIP) and not code.startswith(f"each_seen({tag})."),
            "failed_tracking": correct and not passed,
            ("none", "single", "together")[len(targets)]: passed,
        }
    return scores, results


def audit(path, robot, seeds, control=False, world=None):
    counts = {mode: Counter() for mode in MODES}
    costs = {mode: [] for mode in MODES}
    pairs = {a+"_to_"+b: Counter() for a, b in (("direct", "observed"), ("direct", "request"),
                                                ("observed", "request"))}
    physics = Counter()
    for seed, row in zip(seeds, read(path), strict=True):
        case = scenario(robot, seed)
        marks, results = inspect(row, case, control)
        for key, stats in pairs.items():
            plans.compare(stats, marks, *key.split("_to_"))
        for code, outcome in results.items():
            label = ("wait", "single", "together")[len(outcome["targets"])]
            physics[label] += 1
            physics[label+"_miss"] += int(not outcome["passed"])
            for metric in ("lag_ms", "peak_idle_mm", "max_error_mm"):
                physics[metric] = max(physics[metric], round(outcome[metric], 5))
            if world is not None:
                branch = plans.execute(world, rerun(world, row), case, code)
                require(equal(branch, row["branches"][code]), "Physical replay changed")
        for decision in row["decisions"]:
            costs[decision["mode"]].append(decision["reply"])
        for mode, count in counts.items():
            both = 0
            for tag, way in product(probe.TAGS, plans.DIRECTIONS):
                pair = [marks[mode, tag, way, rev] for rev in (False, True)]
                both += int(all(item["passed"] for item in pair))
                for item in pair:
                    count.update({k: int(v) for k, v in item.items()})
                    count[case["language"]] += int(item["passed"])
            count["both"] += both
            count["complete"] += int(both == 4)
    for mode, data in costs.items():
        counts[mode].update({"calls": 0 if control else len(data), "median_s": median(d["seconds"] for d in data),
                             **{k: sum(d[k] for d in data) for k in ("input_tokens", "output_tokens")}})
    return {"robot": robot, "openings": len(seeds), "per_mode": 8*len(seeds), "physical": physics,
            "comparisons": pairs, **counts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "audit", "replay"))
    parser.add_argument("robot", choices=moves.ROBOTS)
    parser.add_argument("--control", action="store_true")
    parser.add_argument("--development", action="store_true")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    seeds, label = (DEV, "dev") if args.development else (TEST, "test")
    robot = args.robot
    path = args.out or ROOT / f"{robot}-{label}.jsonl.gz"
    if args.control and not args.out:
        parser.error("Keep scripted controls in a separate file")
    with moves.station(robot) if args.action != "audit" else nullcontext() as world:
        if args.action == "run":
            with nullcontext() if args.control else Inference(args.model) as agent:
                def rows():
                    for seed in seeds:
                        case = scenario(robot, seed)
                        row = episode(world, case, agent)
                        marks, _ = inspect(row, case, args.control)
                        print(robot, seed, sum(g["passed"] for g in marks.values()), flush=True)
                        yield row
                save(path, rows())
        report = audit(path, robot, seeds, args.control, world if args.action == "replay" else None)
        print(json.dumps(report, allow_nan=False, ensure_ascii=False))


if __name__ == "__main__":
    main()
