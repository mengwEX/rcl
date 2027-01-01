"""Move a peer selected by a measured rise or fall on four simulated robots."""

import argparse
import json
import math
from collections import Counter
from contextlib import nullcontext
from itertools import product
from pathlib import Path
from statistics import median
from unittest.mock import patch

from benchmarks.walking import dispatch, equal, read, require, save
from rcl import RCLError, cues
from rcl.compact import COMPACT
from rcl.move_reference import from_moves
from rcl.receipt import verify_wait

from . import move_choices as moves
from .contact.inference import Inference, checkpoint, rgb_digest
from .walking import check_reply, decode

DEV, TEST = range(65200, 65204), range(65216, 65232)
ROOT = moves.ROOT / "cues"
TAGS = ("rose", "fell")
MODES = ("direct", "conditional")
SKIP = "skip()"
ROLE = """Operate a simulated robot. Copy exactly one complete line from available.
The current tags come from the measured change in height of each part.
rose means at least 12 mm higher. fell means at least 12 mm lower.
if_seen(tag) chooses the part with that tag and skips the action when the tag is absent.
skip() requests no action. Use only the condition in the request. Never substitute a different tag.
No explanation."""


def scenario(robot, seed):
    require(robot in moves.ROBOTS and (seed in DEV or seed in TEST), "Unknown cue case")
    i = seed - (DEV if seed in DEV else TEST).start
    return {"robot": robot, "seed": seed, "side": ("left", "right")[i % 2], "axis": ("up", "down")[i//2 % 2],
            "language": ("en", "zh")[i % 2 if seed in DEV else i//4 % 2], "mm": 24 if seed in DEV else 28,
            "advance": 20 if seed in DEV else (18, 22)[i//8]}


def paths(case):
    return tuple(side+"."+moves.part(case) for side in ("left", "right"))


def method(case):
    return f"move_mm(forward,{case['advance']},800ms)"


def request(case, tag):
    distance = case["advance"]
    if case["language"] == "zh":
        verb = "升高" if tag == "rose" else "降低"
        return f"如果有一侧刚才{verb}了至少 12 毫米，就让这一侧用 800 毫秒向前移动 {distance} 毫米。否则跳过。"
    return (f"If a part just {tag} by at least 12 mm, move that part forward {distance} mm in 800 milliseconds. "
            "Otherwise skip the move.")


def reading(case, first, image):
    """The condition uses measurements on both nodes. No commanded direction or target is an input."""
    before, after = first["before"], first["after"]
    labels = {}
    for site in paths(case):
        dz = moves.point(after, site)[2]-moves.point(before, site)[2]
        require(math.isfinite(dz), "Missing height")
        labels[site] = ["rose"] if dz >= .012 else ["fell"] if dz <= -.012 else []
    return {"exposure": f"tick{after['scene']['tick']}.{image}", "readings": labels}


def choices(case, view, tag, mode, reverse):
    names = paths(case) if mode == "direct" else tuple(f"if_seen({t})" for t in TAGS)
    lines = [name+"."+method(case) for name in names]+[SKIP]
    if reverse:
        lines.reverse()
    prompt = {"request": request(case, tag), "observation": view.describe(), "available": lines}
    return json.dumps(prompt, ensure_ascii=False, separators=(",", ":")), None, lines


def expected(case, sample, tag):
    matches = [key for key, values in sample["readings"].items() if tag in values]
    require(len(matches) <= 1, "Ambiguous measurement")
    return matches[0]+"."+method(case) if matches else SKIP


def bind(reply, offered, case, tree, sample, mode, tag):
    code = decode(reply["raw"], tree, offered)
    if mode == "direct" or code in (None, SKIP):
        return {"code": code, "selected": code, "guarded": code}
    view = cues.observe(tree, paths(case), TAGS, **sample)
    direct = view.resolve(code, tree, **sample)
    scoped = cues.observe(tree, paths(case), TAGS, required_tag=tag, **sample)
    try:
        guarded = scoped.resolve(code, tree, required_tag=tag, **sample).source or SKIP
    except RCLError as error:
        if error.detail["code"] != "SCOPE":
            raise
        guarded = None
    return {"code": code, "selected": direct.source or SKIP, "guarded": guarded}


def trials(case):
    for index, (tag, reverse) in enumerate(product(TAGS, (False, True))):
        for mode in moves.rotate(MODES, case["seed"]+index):
            yield tag, mode, reverse


def opening(world, case):
    host, ready = moves.reset(world, case)
    source = moves.move(case, case["side"], case["axis"])
    first, live, png = moves.start_followup(world, case, host, source)
    image = rgb_digest(png)
    return host, live, png, {"case": case, "ready": ready, "first": first, "image": image,
                            "sample": reading(case, live, image)}


def execute(world, host, case, code, *, request="follow", live=None):
    """A separate timed hold probes what happens without a model movement."""
    samples = []
    peers = paths(case)

    def append(tick, positions):
        samples.append({"tick": tick, "positions_m": dict(zip(peers, positions, strict=True))})

    if moves.part(case) == "tool":
        advance = world.rig.advance

        def record(command):
            advance(command)
            # Driver.execute increments tick immediately after advance returns.
            append(host.driver.tick+1, world.rig.measure()[:, :3].tolist())

        recorder = patch.object(world.rig, "advance", record)
    else:
        def record(bot, _):
            append(bot.episode.ticks, [bot.u.data.site(side+"_hand").xpos.tolist() for side in ("left", "right")])

        recorder = patch.object(host, "on_tick", record)
    with recorder:
        step = dispatch(host, code, request, live=live)
    trace = {k: step["receipt"][k] for k in ("request_id", "before", "after")}
    return {"step": step, "trace": {**trace, "samples": samples}}


def rerun(world, row):
    host, _, _, before = opening(world, row["case"])
    require(equal(before, {key: row[key] for key in before}), "Different opening, camera or tags")
    return host


def feedback_wait(world, row):
    """Repeat the same G1 opening and run the same wait with both targets anchored."""
    require(row["case"]["robot"] == "g1" and not world.hold_hands, "Unexpected hand controller")
    with patch.object(world, "hold_hands", True):
        return execute(world, rerun(world, row), row["case"], moves.WAIT)


def episode(world, case, agent):
    host, live, image, row = opening(world, case)
    tree, sample = live["after"], row["sample"]
    view = cues.observe(tree, paths(case), TAGS, **sample)
    row.update(model=checkpoint() if agent else None, role=ROLE, decisions=[], branches={})
    for tag, mode, reverse in trials(case):
        offered = choices(case, view, tag, mode, reverse)
        if agent is None:
            scripted = expected(case, sample, tag) if mode == "direct" else f"if_seen({tag})."+method(case)
            reply = {"raw": scripted, "seconds": 0, "input_tokens": 0, "output_tokens": 0}
        else:
            reply = agent(ROLE, offered[0], image)
        require(host.observe() == tree, "Changed state before binding")
        decision = bind(reply, offered, case, tree, sample, mode, tag)
        row["decisions"].append(dict(tag=tag, mode=mode, reverse=reverse, user=offered[0], reply=reply, **decision))
    for code in commands(row["decisions"]):
        if row["branches"]:
            host = rerun(world, row)
        row["branches"][code] = execute(world, host, case, code)
    if case["robot"] == "g1":
        row["feedback_wait"] = feedback_wait(world, row)
    return row


def action(code):
    return moves.WAIT if code in (None, SKIP) else code


def commands(decisions):
    # Always probe the wait once, even if every proposal would move.
    actions = [action(d[k]) for d in decisions for k in ("selected", "guarded")]
    return list(dict.fromkeys([*actions, moves.WAIT]))


def physical(first, code, branch, case, *, request="follow"):
    step, trace = branch["step"], branch["trace"]
    moves.check_step(step, code, request)
    before, after = step["before"], step["after"]
    samples = trace["samples"]
    require(before == first["after"] and len(samples)*before["scene"]["tick_ms"] == 800
            and step["receipt"]["elapsed_ms"] == 800, "Inconsistent follow-up clock")
    if moves.part(case) == "hand":
        require(next(n for n in after["nodes"] if n["path"] == "body")["state"]["support"] == "both",
                "Lost double support")
    if code == moves.WAIT:
        result = verify_wait(before, code, step["receipt"], after, request_id=request, syntax=COMPACT,
                             trace=trace, paths=paths(case), max_drift_m=.015)
        return result["within_limit"], max(result["peak_m"].values())*1000
    require(set(trace) == {"request_id", "before", "after", "samples"}
            and all(trace[k] == step["receipt"][k] for k in ("request_id", "before", "after")),
            "Unrelated motion trace")
    for tick, frame in enumerate(samples, before["scene"]["tick"]+1):
        require(type(frame["tick"]) is int and frame["tick"] == tick
                and set(frame["positions_m"]) == set(paths(case)), "Missing tick or peer")
        for site, xyz in frame["positions_m"].items():
            require(len(xyz) == 3 and all(type(v) in (int, float) and math.isfinite(v) for v in xyz),
                    "Expected three coordinates")
            if tick == after["scene"]["tick"]:
                require(math.dist(xyz, moves.point(after, site)) <= 1e-8, "Changed last measurement")
    from_moves(before, code, step["receipt"], after, request_id=request)
    return True, max(report["error"] for report in step["receipt"]["reports"])*1000


def inspect(row, case, control=False):
    require(row["case"] == case and row["model"] == (None if control else checkpoint())
            and row["role"] == ROLE and len(row["image"]) == 64 and len(bytes.fromhex(row["image"])) == 32,
            "Changed case or reader")
    first = row["first"]
    if moves.part(case) == "hand":
        moves.check_step(row["ready"], moves.STAND, "ready")
        require(row["ready"]["after"] == first["before"], "Wrong initial position")
    else:
        require(row["ready"] is None, "Unexpected standing phase")
    moves.check_step(first, moves.move(case, case["side"], case["axis"]), "first")
    tree = first["after"]
    sample = reading(case, first, row["image"])
    require(sample == row["sample"], "Unrelated displacement labels")
    view = cues.observe(tree, paths(case), TAGS, **sample)
    active = dict(zip(("up", "down"), TAGS, strict=True))[case["axis"]]
    require(sample["readings"] == {p: [active] if p.startswith(case["side"]+".") else [] for p in paths(case)},
            "The opening did not produce a single measured cue")
    require(list(row["branches"]) == commands(row["decisions"]), "Changed set of physical branches")
    outcomes = {k: physical(first, k, v, case) for k, v in row["branches"].items()}
    require(("feedback_wait" in row) == (case["robot"] == "g1"), "Wrong controller comparison")
    alternate = physical(first, moves.WAIT, row["feedback_wait"], case) if "feedback_wait" in row else None
    marks = []
    for d, (tag, mode, reverse) in zip(row["decisions"], trials(case), strict=True):
        require((tag, mode) == (d["tag"], d["mode"]) and reverse is d["reverse"], "Wrong request or order")
        offered = choices(case, view, tag, mode, reverse)
        values = bind(d["reply"], offered, case, tree, sample, mode, tag)
        require(all(d[k] == v for k, v in values.items()) and d["user"] == offered[0], "Changed binding")
        if control:
            raw = expected(case, sample, tag) if mode == "direct" else f"if_seen({tag})."+method(case)
            require(d["reply"] == {"raw": raw, "seconds": 0, "input_tokens": 0, "output_tokens": 0},
                    "Changed scripted proposal")
        else:
            check_reply(d, offered, tree, 1)
        target = expected(case, sample, tag)
        for label, key in [(mode, "selected")] + ([("guarded", "guarded")] if mode == "conditional" else []):
            selected = values[key]
            passed = selected == target and outcomes[action(selected)][0]
            corrected = selected == target and alternate[0] if target == SKIP and alternate else passed
            moved = selected not in (None, SKIP)
            marks.append({"mode": label, "tag": tag, "reverse": reverse, "passed": passed,
                          "with_feedback": corrected, "requested_tag": values["code"] == f"if_seen({tag})."+method(case),
                          "absent": target == SKIP, "invalid": values["code"] is None,
                          "refused": selected is None and values["code"] is not None,
                          "wrong_arm": moved and target != SKIP and selected != target,
                          "moved_on_absence": moved and target == SKIP,
                          "explicit_skip": values["code"] == SKIP})
    return marks, outcomes, alternate


def audit(path, robot, seeds, control=False, world=None):
    metrics = {name: Counter() for name in (*MODES, "guarded")}
    differences = {name: Counter() for name in ("conditional", "guarded")}
    costs = {name: [] for name in MODES}
    total = 0
    max_hold = max_error = max_feedback = 0.0
    holds = feedback_holds = holds_gained = holds_lost = 0
    for seed, row in zip(seeds, read(path), strict=True):
        case = scenario(robot, seed)
        marks, physicals, alternate = inspect(row, case, control)
        total += len(physicals)
        holds += int(physicals[moves.WAIT][0])
        if alternate is not None:
            total += 1
            max_feedback = max(max_feedback, alternate[1])
            feedback_holds += int(alternate[0])
            holds_gained += int(alternate[0] and not physicals[moves.WAIT][0])
            holds_lost += int(not alternate[0] and physicals[moves.WAIT][0])
            if world is not None:
                require(equal(feedback_wait(world, row), row["feedback_wait"]), "Feedback wait differs")
        for code, (_, error) in physicals.items():
            if world is not None:
                result = execute(world, rerun(world, row), case, code)
                require(equal(result, row["branches"][code]), "Physical replay differs")
            if code == moves.WAIT:
                max_hold = max(max_hold, error)
            else:
                max_error = max(max_error, error)
        for decision in row["decisions"]:
            costs[decision["mode"]].append(decision["reply"])
        direct = {(m["tag"], m["reverse"]): m for m in marks if m["mode"] == "direct"}
        for item in marks:
            if item["mode"] == "direct":
                continue
            previous = direct[item["tag"], item["reverse"]]
            delta = differences[item["mode"]]
            lost = previous["passed"] and not item["passed"]
            delta["gains"] += int(item["passed"] and not previous["passed"])
            delta["losses"] += int(lost)
            delta["lost_matches"] += int(lost and not item["absent"])
            delta["new_motion_on_absence"] += int(item["moved_on_absence"] and not previous["moved_on_absence"])
            delta["new_wrong_arm"] += int(item["wrong_arm"] and not previous["wrong_arm"])
        for name, count in metrics.items():
            group = [item for item in marks if item["mode"] == name]
            count["complete"] += int(all(item["passed"] for item in group))
            if alternate is not None:
                count["feedback_complete"] += int(all(item["with_feedback"] for item in group))
            for tag in TAGS:
                count["both"] += int(all(item["passed"] for item in group if item["tag"] == tag))
                if alternate is not None:
                    count["feedback_both"] += int(all(i["with_feedback"] for i in group if i["tag"] == tag))
            for item in group:
                if alternate is not None:
                    count["feedback_passed"] += int(item["with_feedback"])
                if name != "direct":
                    count["requested_tag"] += int(item["requested_tag"])
                for key in ("passed", "absent", "invalid", "refused", "wrong_arm", "moved_on_absence", "explicit_skip"):
                    count[key] += int(item[key])
                count["matched"] += int(item["passed"] and not item["absent"])
                count["skipped"] += int(item["passed"] and item["absent"])
                count[case["language"]] += int(item["passed"])
    for name, data in costs.items():
        metrics[name].update({"calls": 0 if control else len(data), "median_s": median(d["seconds"] for d in data),
                              **{k: sum(d[k] for d in data) for k in ("input_tokens", "output_tokens")}})
    feedback = {"feedback_holds": feedback_holds, "max_feedback_mm": round(max_feedback, 4),
                "holds_gained": holds_gained, "holds_lost": holds_lost} if robot == "g1" else {}
    return {"robot": robot, "openings": len(seeds), "physical_branches": total, "per_mode": 4*len(seeds),
            "holds": holds, "vs_direct": differences, **feedback,
            "max_hold_mm": round(max_hold, 4), "max_error_mm": round(max_error, 4), **metrics}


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
    target = args.out or ROOT / f"{robot}-{label}.jsonl.gz"
    if args.control and not args.out:
        parser.error("Use a separate output file for scripted controls")
    with moves.station(robot) if args.action != "audit" else nullcontext() as world:
        if args.action == "run":
            with nullcontext() if args.control else Inference(args.model) as agent:
                def rows():
                    for seed in seeds:
                        case = scenario(robot, seed)
                        row = episode(world, case, agent)
                        marks, _, _ = inspect(row, case, args.control)
                        print(robot, seed, sum(g["passed"] for g in marks), flush=True)
                        yield row
                save(target, rows())
        report = audit(target, robot, seeds, args.control, world if args.action == "replay" else None)
        print(json.dumps(report, allow_nan=False, ensure_ascii=False))


if __name__ == "__main__":
    main()
