"""Choose a conditional movement from the request, then apply the measured labels."""

import argparse
import json
from collections import Counter
from contextlib import nullcontext
from itertools import product
from pathlib import Path
from statistics import median
from unittest.mock import patch

from benchmarks.walking import equal, read, require, save
from rcl import cues

from . import move_choices as moves
from . import move_cues as probe
from .contact.inference import Inference, checkpoint
from .walking import check_reply, decode

DEV, TEST = range(65600, 65604), range(65616, 65632)
ROOT = moves.ROOT / "plans"
MODES = ("direct", "observed", "camera", "request")
DIRECTIONS = ("forward", "back")
SKIP = probe.SKIP
ROLE = """Write a program for the request. Copy exactly one line from available.
rose means a rise of at least 12 mm. fell means a drop of at least 12 mm.
if_seen(tag) tests the requested change on the robot and skips the move if the tag is absent.
It is valid to write if_seen even when the condition has not been measured yet.
Use the condition and movement named in the request. Never substitute a different condition.
skip() means no action. No explanation."""
PLAIN = "\n".join(line for line in ROLE.splitlines() if "if_seen" not in line)
WORDING = {
    "plain": PLAIN,
    "guided": PLAIN + """
Look for the requested change under observation.tags. An empty list means no change qualified on that part.
If no part has the requested tag, copy skip(). Otherwise copy the line on that part in the requested direction.
Check the tag first, then the direction. Do not add a condition to the line.""",
}
WORDING_PAIRS = (("direct", "plain"), ("direct", "guided"), ("plain", "guided"),
                 ("plain", "request"), ("guided", "request"))


def scenario(robot, seed):
    require(robot in moves.ROBOTS and (seed in DEV or seed in TEST), "Unknown plan case")
    dev = seed in DEV
    i = seed - (DEV if dev else TEST).start
    return dict(robot=robot, seed=seed, side=("left", "right")[i % 2], axis=("up", "down")[i//2 % 2],
                language=("en", "zh")[i % 2 if dev else i//4 % 2], mm=22 if dev else 26,
                distance=20 if dev else (16, 24)[i//8], pose_wait=robot == "g1")


def method(case, direction):
    return f"move_mm({direction},{case['distance']},800ms)"


def request(case, tag, direction):
    d = case["distance"]
    if case["language"] == "zh":
        change = {"rose": "上升", "fell": "下降"}[tag]
        way = {"forward": "前", "back": "后"}[direction]
        return f"若刚才有一侧{change}了至少 12 毫米，就让它用 800 毫秒往{way}移 {d} 毫米。没有就跳过。"
    return (f"If a part just {tag} by at least 12 mm, move it {direction} by {d} mm over 800 ms. "
            "Skip this action if neither qualifies.")


def trials(case, *, wording=False):
    modes = tuple(WORDING) if wording else MODES
    for i, (tag, way, reverse) in enumerate(product(probe.TAGS, DIRECTIONS, (False, True))):
        for mode in moves.rotate(modes, case["seed"] + i):
            yield tag, way, reverse, mode


def menu_for(case, tree):
    return cues.offer(tree, probe.paths(case), probe.TAGS, [method(case, d) for d in DIRECTIONS])


def offer(case, menu, tag, way, reverse, mode, view=None):
    """The text-only planner and the camera-only planner never receive measured tags."""
    require((view is not None) == (mode in ("direct", "observed")), "Wrong reading access")
    if mode == "direct":
        choices = [p+"."+m for p in menu.paths for m in menu.methods]
    else:
        choices = menu.choices()
    choices.append(SKIP)
    if reverse:
        choices.reverse()
    message = dict(request=request(case, tag, way))
    if view:
        message["observation"] = view.describe()
    message["available"] = choices
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")), None, choices


def target(case, sample, tag, way):
    parts = [k for k, tags in sample["readings"].items() if tag in tags]
    require(len(parts) <= 1, "Uncertain target")
    return parts[0]+"."+method(case, way) if parts else SKIP


def program(case, tag, way):
    return f"if_seen({tag})."+method(case, way)


def scripted(case, sample, tag, way, mode):
    return dict(raw=target(case, sample, tag, way) if mode == "direct" else program(case, tag, way),
                input_tokens=0, output_tokens=0, seconds=0)


def select(menu, tree, offered, reply, mode):
    code = decode(reply["raw"], tree, offered)
    if mode == "direct" or code in (None, SKIP):
        return code, None
    return code, menu.select(code, tree)


def resolve(code, plan, tree, sample):
    if plan is None:
        return code
    view = cues.observe(tree, plan.menu.paths, plan.menu.vocabulary, **sample)
    return plan.resolve(view, tree, **sample).source or SKIP


def episode(world, case, agent, *, wording=False):
    host, live, image, row = probe.opening(world, case)
    tree, sample = live["after"], row["sample"]
    menu = menu_for(case, tree)
    row.update(model=checkpoint() if agent else None, role=dict(WORDING) if wording else ROLE, decisions=[], branches={})
    for tag, way, reverse, label in trials(case, wording=wording):
        mode = "direct" if wording else label
        view = cues.observe(tree, menu.paths, menu.vocabulary, **sample) if mode in ("direct", "observed") else None
        offered = offer(case, menu, tag, way, reverse, mode, view)
        if agent is None:
            reply = scripted(case, sample, tag, way, mode)
        elif mode == "request":
            reply = agent.review(ROLE, offered[0])
        else:
            reply = agent(WORDING[label] if wording else ROLE, offered[0], image)
        code, plan = select(menu, tree, offered, reply, mode)
        require(host.observe() == tree, "Changed state while choosing a condition")
        selected = resolve(code, plan, tree, sample)
        row["decisions"].append(dict(tag=tag, direction=way, reverse=reverse, mode=label, user=offered[0],
                                     camera=mode != "request", reply=reply, code=code, selected=selected))
    for code in branches(row):
        if row["branches"]:
            host = probe.rerun(world, row)
        row["branches"][code] = execute(world, host, case, code)
    return row


def branches(row):
    return list(dict.fromkeys([*(probe.action(d["selected"]) for d in row["decisions"]), moves.WAIT]))


def execute(world, host, case, code):
    # Only the independent wait probe changes feedback. All movements use
    # the ordinary controller, including the common initial movement.
    options = patch.object(world, "hold_hand_poses", True) if case["pose_wait"] and code == moves.WAIT else nullcontext()
    with options:
        return probe.execute(world, host, case, code)


def inspect(row, case, control=False, *, wording=False):
    require(row["case"] == case and row["model"] == (None if control else checkpoint())
            and row["role"] == (WORDING if wording else ROLE)
            and len(row["image"]) == 64 and len(bytes.fromhex(row["image"])) == 32,
            "Changed opening or operator")
    first = row["first"]
    if moves.part(case) == "hand":
        moves.check_step(row["ready"], moves.STAND, "ready")
        require(row["ready"]["after"] == first["before"], "Changed initial pose")
    else:
        require(row["ready"] is None, "Unexpected stand")
    moves.check_step(first, moves.move(case, case["side"], case["axis"]), "first")
    tree = first["after"]
    sample = probe.reading(case, first, row["image"])
    active = {"up": "rose", "down": "fell"}[case["axis"]]
    require(sample == row["sample"] and sample["readings"] == {
        k: [active] if k.startswith(case["side"]+".") else [] for k in probe.paths(case)
    }, "Wrong displacement readings")
    menu = menu_for(case, tree)
    require(list(row["branches"]) == branches(row), "Changed physical branches")
    outcomes = {k: probe.physical(first, k, v, case) for k, v in row["branches"].items()}
    scores = {}
    for d, (tag, way, reverse, label) in zip(row["decisions"], trials(case, wording=wording), strict=True):
        mode = "direct" if wording else label
        require((d["tag"], d["direction"], d["mode"]) == (tag, way, label)
                and d["reverse"] is reverse and d["camera"] is (mode != "request"), "Changed case or camera access")
        view = cues.observe(tree, menu.paths, menu.vocabulary, **sample) if mode in ("direct", "observed") else None
        offered = offer(case, menu, tag, way, reverse, mode, view)
        code, plan = select(menu, tree, offered, d["reply"], mode)
        selected = resolve(code, plan, tree, sample)
        require(d["user"] == offered[0] and d["code"] == code and d["selected"] == selected, "Changed selection")
        if control:
            require(d["reply"] == scripted(case, sample, tag, way, mode), "Changed control")
        else:
            check_reply(d, offered, tree, 1)
        expected = target(case, sample, tag, way)
        absent = expected == SKIP
        moved = selected not in (None, SKIP)
        literal = code == program(case, tag, way)
        correct = selected == expected and (mode == "direct" or literal or code == SKIP)
        passed = correct and outcomes[probe.action(selected)][0]
        scores[label, tag, way, reverse] = {
            "passed": passed, "absent": absent, "matched": passed and not absent, "skipped": passed and absent,
            "literal": literal, "invalid": code is None, "explicit_skip": code == SKIP,
            "wrong_tag": plan is not None and not code.startswith(f"if_seen({tag})."),
            "wrong_direction": code not in (None, SKIP) and not code.endswith("."+method(case, way)),
            "wrong_side": moved and not absent and selected.split(".")[0] != expected.split(".")[0],
            "moved_on_absence": moved and absent,
        }
    return scores, outcomes


def pair_baseline(row, original, case, control):
    """The direct trials may change the role only. Compare all common physical branches."""
    previous, _ = inspect(original, case, control)
    require(all(equal(row[key], original[key]) for key in ("case", "model", "ready", "first", "image", "sample")),
            "Changed input between studies")
    messages = {(d["tag"], d["direction"], d["reverse"]): d["user"]
                for d in original["decisions"] if d["mode"] == "direct"}
    require(all(d["user"] == messages[d["tag"], d["direction"], d["reverse"]] for d in row["decisions"]),
            "Different direct menu")
    for code in row["branches"].keys() & original["branches"].keys():
        require(equal(row["branches"][code], original["branches"][code]), "Changed common physical branch")
    return previous


def compare(delta, marks, old, new):
    for tag, way in product(probe.TAGS, DIRECTIONS):
        a = [marks[old, tag, way, r] for r in (False, True)]
        b = [marks[new, tag, way, r] for r in (False, True)]
        for left, right in zip(a, b, strict=True):
            delta["gained"] += int(right["passed"] and not left["passed"])
            delta["lost"] += int(left["passed"] and not right["passed"])
            delta["lost_match"] += int(left["matched"] and not right["matched"])
            for name in ("moved_on_absence", "wrong_side", "wrong_direction", "invalid"):
                delta["new_"+name] += int(right[name] and not left[name])
        both, revised = (all(item["passed"] for item in pair) for pair in (a, b))
        delta["pairs_gained"] += int(revised and not both)
        delta["pairs_lost"] += int(both and not revised)


def audit(path, robot, seeds, control=False, world=None, *, baseline=None):
    wording = baseline is not None
    counts = {k: Counter() for k in (WORDING if wording else MODES)}
    pairs = WORDING_PAIRS if wording else [(m, "request") for m in MODES[:-1]]
    comparisons = {(a, b): Counter() for a, b in pairs}
    costs = {mode: [] for mode in counts}
    holds = physicals = 0
    drift = movement = 0.
    originals = read(baseline) if wording else [None]*len(seeds)
    for seed, row, original in zip(seeds, read(path), originals, strict=True):
        case = scenario(robot, seed)
        marks, outcomes = inspect(row, case, control, wording=wording)
        if wording:
            marks.update(pair_baseline(row, original, case, control))
        for (old, new), delta in comparisons.items():
            compare(delta, marks, old, new)
        holds += int(outcomes[moves.WAIT][0])
        drift = max(drift, outcomes[moves.WAIT][1])
        for code, (_, mm) in outcomes.items():
            physicals += 1
            if code != moves.WAIT:
                movement = max(movement, mm)
            if world is not None:
                result = execute(world, probe.rerun(world, row), case, code)
                require(equal(result, row["branches"][code]), "Different physical replay")
        for d in row["decisions"]:
            costs[d["mode"]].append(d["reply"])
        for mode, count in counts.items():
            cases = []
            for tag, way in product(probe.TAGS, DIRECTIONS):
                pair = []
                for rev in (False, True):
                    item = marks[mode, tag, way, rev]
                    count.update({k: int(v) for k, v in item.items()})
                    count[case["language"]] += int(item["passed"])
                    pair.append(item["passed"])
                both = all(pair)
                count["both"] += int(both)
                cases.append(both)
            count["complete"] += int(all(cases))
    for name, data in costs.items():
        counts[name].update({"calls": 0 if control else len(data), "median_s": median(d["seconds"] for d in data),
                             **{k: sum(d[k] for d in data) for k in ("input_tokens", "output_tokens")}})
    return {"robot": robot, "openings": len(seeds), "physical_branches": physicals, "per_mode": 8*len(seeds),
            "holds": holds, "max_hold_mm": round(drift, 4), "max_error_mm": round(movement, 4),
            ("comparisons" if wording else "vs_request"): {
                (a+"_to_"+b if wording else a): stats for (a, b), stats in comparisons.items()}, **counts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "audit", "replay"))
    parser.add_argument("robot", choices=moves.ROBOTS)
    parser.add_argument("--control", action="store_true")
    parser.add_argument("--development", action="store_true")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--wording", action="store_true", help="Two direct roles paired with the first study")
    parser.add_argument("--baseline", type=Path, help="Override the original records for --wording")
    args = parser.parse_args()
    seeds, label = (DEV, "dev") if args.development else (TEST, "test")
    robot = args.robot
    filename = f"{robot}-{label}.jsonl.gz"
    target = args.out or (ROOT.with_name("wording") if args.wording else ROOT) / filename
    if args.baseline and not args.wording:
        parser.error("--baseline requires --wording")
    baseline = (args.baseline or ROOT / filename) if args.wording else None
    if args.control and not args.out:
        parser.error("Use a separate output file for scripted controls")
    if args.action == "run" and baseline is not None:
        audit(baseline, robot, seeds, args.control)
    with moves.station(robot) if args.action != "audit" else nullcontext() as world:
        if args.action == "run":
            with nullcontext() if args.control else Inference(args.model) as agent:
                def rows():
                    for seed in seeds:
                        case = scenario(robot, seed)
                        row = episode(world, case, agent, wording=args.wording)
                        marks, _ = inspect(row, case, args.control, wording=args.wording)
                        print(robot, seed, sum(g["passed"] for g in marks.values()), flush=True)
                        yield row
                save(target, rows())
        report = audit(target, robot, seeds, args.control, world if args.action == "replay" else None,
                       baseline=baseline)
        print(json.dumps(report, allow_nan=False, ensure_ascii=False))


if __name__ == "__main__":
    main()
