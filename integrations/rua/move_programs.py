"""Choose both lines of a height-conditioned program before moving a robot."""

import argparse
import json
import math
from collections import Counter
from contextlib import nullcontext
from decimal import Decimal
from itertools import product
from pathlib import Path
from statistics import median

from benchmarks.walking import equal, read, require, save
from rcl import RCLError
from rcl.move_reference import HeightPlan

from . import move_choices as moves
from . import move_cues as probe
from . import move_groups as groups
from . import move_plans as plans
from .contact.inference import Inference, checkpoint

DEV, TEST = range(65800, 65804), range(65816, 65832)
ROOT = moves.ROOT / "programs"
MODES = ("split", "together")
AXES = tuple(product(("up", "down"), repeat=2))
COMMON = """Plan both moves before the robot starts. Copy only complete lines from the menus.
The opening moves both sides together. In the response, each_seen(rose) covers every part that rises
by the requested minimum. each_seen(fell) covers every part that drops by the requested minimum.
Use the requested change and direction, even if no part is expected to qualify.
The robot measures the result and skips the second movement if none qualify. No explanation."""
ROLES = dict(opening=COMMON+"\nGive one line from opening only.",
             response=COMMON+"\nGive one line from response only.",
             together=COMMON+"\nGive exactly two lines. First copy one from opening, then one from response.")


def scenario(robot, seed):
    require(robot in moves.ROBOTS and (seed in DEV or seed in TEST), "Unexpected program case")
    dev = seed in DEV
    i = seed - (DEV if dev else TEST).start
    mm = 22 if dev else 26
    return dict(robot=robot, seed=seed, axes=list(AXES[i % 4]), mm=mm,
                threshold=mm if (i//2 if dev else i//8) else 12,
                language=("en", "zh")[i % 2 if dev else i//4 % 2],
                distance=20 if dev else 24, pose_wait=robot == "g1")


def request(case, tag, way):
    mm, threshold, d = (case[k] for k in ("mm", "threshold", "distance"))
    left, right = case["axes"]
    if case["language"] == "zh":
        axis = {"up": "上", "down": "下"}
        verb = {"rose": "上升", "fell": "下降"}[tag]
        direction = {"forward": "前", "back": "后"}[way]
        return (f"用 800 毫秒，左侧向{axis[left]}、右侧向{axis[right]}，同时各移 {mm} 毫米。"
                f"随后让实际{verb}至少 {threshold} 毫米的所有部位同时向{direction}移 {d} 毫米，"
                "用时 800 毫秒。没有符合的就跳过第二步。")
    return (f"Over 800 ms move the left side {left} and the right side {right} together, {mm} mm each. "
            f"Then move all parts that actually {tag} by at least {threshold} mm "
            f"{way} together by {d} mm in 800 ms. Skip the second step if none qualify.")


def trials(case):
    for i, triple in enumerate(product(probe.TAGS, plans.DIRECTIONS, (False, True))):
        for mode in moves.rotate(MODES, case["seed"]+i):
            yield *triple, mode


def menus(tree, case, reverse):
    openings = [groups.initial({**case, "axes": axes}) for axes in AXES]
    if reverse:
        openings.reverse()
    return openings, groups.menu_for(tree, case)


def parse(tree, case, reverse, texts):
    openings, menu = menus(tree, case, reverse)
    if len(texts) == 2:
        texts = [t.replace("\r\n", "\n").removesuffix("\n") for t in texts]
        if any("\n" in t or "\r" in t for t in texts):
            return None
    try:
        return HeightPlan.read("\n".join(texts), tree, menu=menu, openings=openings, request_id="first",
                               threshold_mm=case["threshold"])
    except RCLError:
        return None


def decide(tree, case, trial, *, agent=None, recorded=None):
    tag, way, reverse, mode = trial
    openings, menu = menus(tree, case, reverse)
    user = json.dumps(dict(request=request(case, tag, way), opening=openings,
                           response=menu.choices(reverse=reverse)), ensure_ascii=False, separators=(",", ":"))
    roles = ("together",) if mode == "together" else ("opening", "response")
    if recorded is not None:
        replies = recorded
        require(len(replies) == len(roles), "Missing or additional model call")
        for reply in replies:
            require(set(reply) == {"raw", "input_tokens", "output_tokens", "seconds"}
                    and isinstance(reply["raw"], str)
                    and type(reply["input_tokens"]) is int and reply["input_tokens"] > 0
                    and type(reply["output_tokens"]) is int and 0 < reply["output_tokens"] <= checkpoint()["budget"]
                    and type(reply["seconds"]) in (int, float) and math.isfinite(reply["seconds"])
                    and reply["seconds"] >= 0, "Invalid generation record")
    elif agent is not None:
        replies = [agent.review(ROLES[r], user) for r in roles]
    else:
        lines = [groups.initial(case), groups.program(case, tag, way)]
        replies = [dict(raw=text, input_tokens=0, output_tokens=0, seconds=0)
                   for text in (["\n".join(lines)] if mode == "together" else lines)]
    plan = parse(tree, case, reverse, [r["raw"] for r in replies])
    return dict(tag=tag, way=way, reverse=reverse, mode=mode, user=user, replies=replies,
                opening=plan.opening if plan else None, rule=plan.choice.source if plan else None)


def setup(world, case):
    host, ready = moves.reset(world, case)
    tree = host.observe()
    saved = dict(tree, snapshot=f't{tree["scene"]["tick"]}-r{tree.get("instruction_revision", 0)}')
    return host, tree, dict(ready=ready, start=saved)


def selected(decisions):
    return dict.fromkeys(d["opening"] for d in decisions if d["opening"])


def prepare(tree, case, decisions, opening):
    frozen = {}
    for d in decisions:
        if d["opening"] == opening and d["rule"] not in frozen:
            entry = parse(tree, case, d["reverse"], [r["raw"] for r in d["replies"]])
            require(entry and entry.opening == opening and entry.choice.source == d["rule"], "Program changed")
            frozen[d["rule"]] = entry
    return frozen


def responses(frozen, first):
    return {key: plan.resolve(first["receipt"], first["after"]).source for key, plan in frozen.items()}


def run_branch(world, row, opening, previous=None, code=None):
    case = row["case"]
    host, tree, start = setup(world, case)
    require(all(equal(v, row[k]) for k, v in start.items()), "Changed starting pose")
    frozen = prepare(tree, case, row["decisions"], opening)
    require(host.observe() == tree, "World changed before dispatch")
    live = {}
    first = probe.execute(world, host, case, opening, request="first", live=live)
    require(live["before"] == tree and live["after"] == host.observe(), "Different opening observation")
    choices = responses(frozen, live)
    if previous is None:
        return host, dict(first=first, choices=choices, branches={})
    require(equal(first, previous["first"]) and choices == previous["choices"]
            and (code == moves.WAIT or code in choices.values()), "Opening or response changed")
    return plans.execute(world, host, case, code)


def commands(choices):
    return dict.fromkeys([*(code for code in choices.values() if code), moves.WAIT])


def simulate(world, row):
    results = {}
    for opening in selected(row["decisions"]):
        host, item = run_branch(world, row, opening)
        for code in commands(item["choices"]):
            if item["branches"]:
                record = run_branch(world, row, opening, item, code)
            else:
                record = plans.execute(world, host, row["case"], code)
            item["branches"][code] = record
        results[opening] = item
    return results


def episode(world, case, agent):
    host, tree, start = setup(world, case)
    row = dict(case=case, roles=dict(ROLES), model=checkpoint() if agent else None, **start)
    row["decisions"] = [decide(tree, case, t, agent=agent) for t in trials(case)]
    require(host.observe() == tree, "World changed during selection")
    row["executions"] = simulate(world, row)
    return row


def oracle(step, case, tag):
    # Independent of the adapter's requested axis and the host's measured-tag resolver.
    def change(part):
        a, b = (Decimal(str(moves.point(step[k], part)[2])) for k in ("before", "after"))
        return (b-a if tag == "rose" else a-b)*1000
    return tuple(p for p in probe.paths(case) if change(p) >= case["threshold"])


def metrics(row, decision, outcomes):
    case = row["case"]
    opening, rule = (decision[k] for k in ("opening", "rule"))
    tag, way = (decision[k] for k in ("tag", "way"))
    issued = opening is not None
    correct = opening == groups.initial(case)
    named = rule == groups.program(case, tag, way)
    result = dict(passed=False, matched=False, invalid=not issued, opening=correct, rule=named,
                  wrong_opening=issued and not correct, wrong_side=False, wrong_direction=False, wrong_tag=False,
                  moved_on_absence=False, ignored_match=False, measured_differs=False, changed_pass=False, tracking=False)
    if not issued:
        return result
    item = row["executions"][opening]
    step = item["first"]["step"]
    expected = oracle(step, case, tag)
    nominal = tuple(r["action"]["target"] for r in step["receipt"]["reports"]
                    if r["action"]["direction"] == ("up" if tag == "rose" else "down"))
    emitted = item["choices"][rule]
    code = emitted or moves.WAIT
    tracking = outcomes[opening]
    motion = tracking[code]
    ok = tracking["first"]["passed"] and motion["passed"]
    exact = (emitted or probe.SKIP) == groups.command(expected, plans.method(case, way))
    passed = correct and named and exact and ok
    result.update(passed=passed, matched=passed and bool(expected), measured_differs=nominal != expected,
                  changed_pass=passed and nominal != expected, wrong_tag=not rule.startswith(f"each_seen({tag})."),
                  moved_on_absence=not expected and bool(emitted), ignored_match=bool(expected) and not emitted,
                  wrong_side=bool(emitted) and tuple(motion["targets"]) != expected,
                  wrong_direction=bool(emitted) and not rule.endswith("."+plans.method(case, way)), tracking=not ok)
    return result


def inspect(row, case, control=False):
    tree = row["start"]
    require(row["case"] == case and row["roles"] == ROLES
            and row["model"] == (None if control else checkpoint()), "Changed case, roles or model")
    if moves.part(case) == "hand":
        moves.check_step(row["ready"], moves.STAND, "ready")
        require(row["ready"]["after"] == tree, "Changed initial posture")
    else:
        require(row["ready"] is None, "Unexpected preparation")
    for trial, entry in zip(trials(case), row["decisions"], strict=True):
        original = decide(tree, case, trial, recorded=None if control else entry["replies"])
        require(original == entry and entry["reverse"] is trial[2], "Prompt, calls or parsed proposal changed")
    require(selected(row["decisions"]).keys() == row["executions"].keys(), "Missing or extra opening")
    outcomes = {}
    for opening, item in row["executions"].items():
        frozen = prepare(tree, case, row["decisions"], opening)
        step = item["first"]["step"]
        responses_by_rule = responses(frozen, step)
        require(responses_by_rule == item["choices"] and commands(responses_by_rule).keys() == item["branches"].keys(),
                "Response choice or branches changed")
        tracked = {"first": groups.tracking({"after": tree}, opening, item["first"], case, request="first")}
        for rule, chosen in responses_by_rule.items():
            tag = rule.split("(", 1)[1].split(")", 1)[0]
            expected = groups.command(oracle(step, case, tag), rule.split(".", 1)[1])
            require((chosen or probe.SKIP) == expected, "Height resolver and endpoint measurements disagree")
        for code, branch in item["branches"].items():
            tracked[code] = groups.tracking(step, code, branch, case)
        outcomes[opening] = tracked
    marks = {(d["mode"], d["tag"], d["way"], d["reverse"]): metrics(row, d, outcomes) for d in row["decisions"]}
    return marks, outcomes


def audit(path, robot, seeds, control=False, world=None):
    counts = {mode: Counter() for mode in MODES}
    times = {mode: [] for mode in MODES}
    paired, physics = Counter(), Counter()
    for seed, row in zip(seeds, read(path), strict=True):
        case = scenario(robot, seed)
        marks, outcomes = inspect(row, case, control)
        plans.compare(paired, marks, *MODES)
        for tag, way, rev in product(probe.TAGS, plans.DIRECTIONS, (False, True)):
            split, together = (marks[m, tag, way, rev] for m in MODES)
            for label in ("wrong_opening", "wrong_tag", "ignored_match", "tracking"):
                paired["new_"+label] += int(together[label] and not split[label])
        for tracked in outcomes.values():
            for code, result in tracked.items():
                key = "opening" if code == "first" else ("wait", "single", "both")[len(result["targets"])]
                physics[key] += 1
                physics[key+"_miss"] += int(not result["passed"])
                for k in ("lag_ms", "peak_idle_mm", "max_error_mm"):
                    physics[k] = max(physics[k], round(result[k], 6))
        if world is not None:
            require(equal(simulate(world, row), row["executions"]), "Different simulation")
        for d in row["decisions"]:
            count = counts[d["mode"]]
            times[d["mode"]].append(sum(r["seconds"] for r in d["replies"]))
            for r in d["replies"]:
                count.update(calls=int(not control), input_tokens=r["input_tokens"], output_tokens=r["output_tokens"])
        for mode, count in counts.items():
            both = 0
            for tag, way in product(probe.TAGS, plans.DIRECTIONS):
                pair = [marks[mode, tag, way, rev] for rev in (False, True)]
                both += int(all(r["passed"] for r in pair))
                for item in pair:
                    count.update({k: int(v) for k, v in item.items()})
                    count[case["language"]] += int(item["passed"])
                    count["nominal" if case["threshold"] == case["mm"] else "lower"] += int(item["passed"])
            count.update(both=both, complete=int(both == 4))
    for mode, durations in times.items():
        counts[mode].update(seconds=round(sum(durations), 4), median_s=round(median(durations), 4))
    return dict(robot=robot, starts=len(seeds), per_mode=8*len(seeds), physical=physics, paired=paired, **counts)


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
        parser.error("Use --out to keep scripted data separate")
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
