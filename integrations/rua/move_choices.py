"""Compare literal and named follow-ups after the same measured hand or tool move."""

import argparse
import io
import json
import math
import random
from contextlib import contextmanager
from itertools import product
from pathlib import Path

from benchmarks.walking import dispatch, equal, read, require, save
from rcl.adapter import Adapter
from rcl.compact import COMPACT, _offset
from rcl.move_reference import from_move
from rcl.receipt import verify_success

from .contact.inference import Inference, checkpoint, rgb_digest
from .walking import check_reply, decode

ROBOTS = ("g1", "h1", "h1hand", "x5")
DEV = range(64300, 64306)
TEST = range(64320, 64344)
AXES = ("forward", "back", "left", "right", "up", "down")
ZH = ("向前", "向后", "向左", "向右", "向上", "向下")
WAIT = "wait_ms(800)"
DECLINE = "decline()"
STAND = "body.stand(2000ms)"
ROOT = Path(__file__).resolve().parents[2] / "results" / "motion"
ROLE = ("Operate the simulated robot. Copy one complete line from available. "
        "Use the robot's axes for directions. World coordinates stay fixed. "
        "If the requested action is unavailable, choose decline() when listed. No explanation.")
REQUESTS = {
    "en": {
        "repeat": "Do the move once more in the same direction. Keep the requested distance and duration.",
        "opposite": "Move the same part in the opposite direction, by the original requested distance and duration.",
        "wait": "Stay still for 800 milliseconds. Do not make another move.",
        "start_position": "Take the same tool to its exact original world position in 800 milliseconds.",
    },
    "zh": {
        "repeat": "沿原方向再做一次刚才的移动，按原要求的距离和时长。",
        "opposite": "让刚才动的部位往反方向移动，距离和时长按原要求。",
        "wait": "保持不动 800 毫秒。不要再移动。",
        "start_position": "用 800 毫秒让刚才的工具准确回到最初的世界坐标位置。",
    },
}


def scenario(robot, seed):
    require(robot in ROBOTS and (seed in DEV or seed in TEST), "Unknown case")
    i = seed-(DEV.start if seed in DEV else TEST.start)
    side = i % 2 if seed in DEV else (i//6) % 2
    lang = (i//2) % 2 if seed in DEV else i//12
    return {"robot": robot, "seed": seed, "side": ("left", "right")[side],
            "axis": AXES[i % 6], "language": ("en", "zh")[lang],
            "mm": 24 if seed in DEV else (20, 32)[(i+side+lang) % 2]}


def part(case):
    return "tool" if case["robot"] == "x5" else "hand"


def move(case, side, way):
    return f"{side}.{part(case)}.move_mm({way},{case['mm']},800ms)"


def request(case):
    side, way, length = (case[k] for k in ("side", "axis", "mm"))
    if case["language"] == "en":
        return f"Move the {side} {part(case)} {way} by {length} mm in 800 milliseconds."
    where = "左" if side == "left" else "右"
    node = "侧工具" if part(case) == "tool" else "手"
    return f"用 800 毫秒把{where}{node}{ZH[AXES.index(way)]}移动 {length} 毫米。"


def rotate(items, seed):
    k = seed % len(items)
    return items[k:]+items[:k]


def prompt(state, binding, lines):
    return json.dumps(state, separators=(",", ":"), ensure_ascii=False), binding, lines


def opening(case):
    lines = [move(case, side, way) for side, way in product(("left", "right"), AXES)]
    random.Random(case["seed"]).shuffle(lines)
    return prompt({"robot": case["robot"], "request": request(case), "available": lines}, None, lines)


def continuations(case, first, *, host=None, refusals=None):
    tree = first["after"]
    ref = from_move(first["before"], first["source"], first["receipt"], tree, request_id="first")
    way = case["axis"]
    opposite = AXES[AXES.index(way) ^ 1]
    inventory = {"repeat": first["source"], "opposite": move(case, case["side"], opposite), "wait": WAIT}
    if part(case) == "tool":
        xyz = ",".join(v[:-2] for v in _offset(ref.start_m, (0, 0, 0)))
        inventory["start_position"] = f"{ref.target}.reach_mm({xyz},800ms)"
    if host is not None:
        _, refusals = ref.offer(tree, list(inventory.values())).preflight(host)
    require(isinstance(refusals, dict) and set(refusals) <= set(inventory.values())
            and all(v in ("LIMIT", "UNREACHABLE", "COLLISION") for v in refusals.values()),
            "Unexpected refusal")
    queries = {}
    for reverse in (False, True):
        ordered = rotate(list(inventory.values()), case["seed"])[::-1 if reverse else 1]
        lines = [s for s in ordered if s not in refusals]
        menu = ref.offer(tree, lines)
        state = menu.describe()
        # Supply the same measured information in both formats.
        state.update(robot=case["robot"], previous=first["source"], unavailable=refusals)
        for key in ("measured_body_mm", "start_world_m"):
            state[key] = [round(x, 9) for x in state[key]]
        for leg, intent in enumerate(inventory):
            task = dict(state, request=REQUESTS[case["language"]][intent])
            order = ("calls", "labels") if (case["seed"]+leg+reverse) % 2 else ("labels", "calls")
            for mode in order:
                named = mode == "labels"
                data = dict(task, available=[*(task["available"] if named else lines), DECLINE])
                queries[intent, reverse, mode] = prompt(data, menu if named else None, lines)
    return inventory, queries, refusals


@contextmanager
def station(robot):
    if robot == "x5":
        from .assets import DEFAULT
        from .workcell import Bench
        bench = Bench(DEFAULT, DEFAULT)
        try:
            yield bench
        finally:
            bench.close()
    else:
        from rcl.sim.robot import Humanoid
        with Humanoid("stand", robot) as host:
            yield host


def photograph(world, case):
    if part(case) == "tool":
        stream = io.BytesIO()
        world.rgb().save(stream, format="PNG")
        return stream.getvalue()
    from rcl.sim.camera import capture
    return capture(world)


def reset(world, case):
    if part(case) == "tool":
        return Adapter(world.reset({}, {})), None
    world.reset(case["seed"])
    standing = dispatch(world, STAND, "ready")
    require(standing["receipt"]["status"] == "succeeded", "Cannot establish double support")
    return world, standing


def proceed(world, host, case, chosen):
    """Sample the moving site on every physics control tick, including a wait."""
    from unittest.mock import patch
    trace = []
    side = case["side"]
    if part(case) == "tool":
        advance = world.rig.advance
        index = ("left", "right").index(side)

        def capture(command):
            advance(command)
            trace.append(world.rig.measure()[index, :3].tolist())

        recorder = patch.object(world.rig, "advance", capture)
    else:
        def capture(bot, plans):
            trace.append(bot.u.data.site(side+"_hand").xpos.tolist())

        recorder = patch.object(host, "on_tick", capture)
    with recorder:
        step = dispatch(host, chosen, "follow")
    return {"step": step, "samples": trace}


def respond(operator, image, tree, options, target, *, follow=False):
    user, menu, _ = options
    if operator is None:
        raw = next(k for k, v in menu.choices if v == target) if menu and target != DECLINE else target
        reply = {"raw": raw, "seconds": 0, "input_tokens": 0, "output_tokens": 0}
    else:
        reply = operator(ROLE, user, image)
    code = DECLINE if follow and reply["raw"].strip() == DECLINE else decode(reply["raw"], tree, options)
    return {"user": user, "reply": reply, "code": code}


def begin(world, case):
    host, ready = reset(world, case)
    photo = photograph(world, case)
    return host, ready, photo


def start_followup(world, case, host, source):
    live = {}
    step = dispatch(host, source, "first", live=live)
    image = photograph(world, case)
    return step, live, image


def reproduce_prefix(world, row):
    case = row["case"]
    host, ready, photo = begin(world, case)
    first, live, image = start_followup(world, case, host, row["first"]["source"])
    require(equal(ready, row["ready"]) and equal(first, row["first"])
            and rgb_digest(photo) == row["initial_image"] and rgb_digest(image) == row["image"],
            "Different state or camera before follow-up")
    require(continuations(case, live, host=host)[2] == row["refused"], "Different preflight")
    return host


def script_target(options, source, refused):
    """A scripted intent reader can name a blocked motion. An action chooser cannot."""
    menu = options[1]
    if source in refused and not (menu and any(v == source for _, v in menu.choices)):
        return DECLINE
    return source


def episode(world, operator, case, *, menus=continuations):
    host, ready, photo = begin(world, case)
    requested = move(case, case["side"], case["axis"])
    decision = respond(operator, photo, host.observe(), opening(case), requested)
    # Do not dispatch a wrong opening. Still measure every follow-up from the assigned prefix.
    matched = decision["code"] == requested
    first, live, image = start_followup(world, case, host, decision["code"] if matched else requested)
    row = {"case": case, "model": checkpoint() if operator else None, "role": ROLE, "ready": ready,
               "initial_image": rgb_digest(photo), "initial": decision, "assigned": not matched,
               "first": first, "image": rgb_digest(image), "decisions": [], "branches": {}}
    inventory, queries, row["refused"] = menus(case, live, host=host)
    for (intent, reverse, mode), options in queries.items():
        wanted = script_target(options, inventory[intent], row["refused"]) if operator is None else None
        answer = respond(operator, image, host.observe(), options, wanted, follow=True)
        row["decisions"].append(dict(intent=intent, reverse=reverse, mode=mode, **answer))
    # A distinct, deterministic physical branch per selected command, shared across equivalent requests.
    for code in dict.fromkeys(d["code"] for d in row["decisions"] if d["code"] not in (None, DECLINE)):
        if row["branches"]:
            host = reproduce_prefix(world, row)
        row["branches"][code] = proceed(world, host, case, code)
    return row


def check_answer(d, offered, tree, target, control, *, follow=False):
    if not control:
        if follow and d["reply"]["raw"].strip() == DECLINE:
            offered = offered[0], None, [DECLINE]
        return check_reply(d, offered, tree, 1)
    expected = respond(None, None, tree, offered, target, follow=follow)
    require(all(d[k] == v for k, v in expected.items()), "Changed mechanical control")


def check_step(item, source, key):
    require(item["source"] == source, "Changed executed call")
    verify_success(item["before"], source, item["receipt"], item["after"], request_id=key, syntax=COMPACT)


def point(tree, site):
    return tree["scene"]["sites"][site]["position_m"]


def physical(first, source, branch):
    item, samples = branch["step"], branch["samples"]
    before = first["after"]
    require(item["before"] == before, "Wrong starting posture")
    check_step(item, source, "follow")
    scene, after = before["scene"], item["after"]
    require(len(samples)*scene["tick_ms"] == item["receipt"]["elapsed_ms"] == 800
            and all(len(p) == 3 and all(type(v) in (int, float) and math.isfinite(v) for v in p)
                    for p in samples), "Incomplete follow-up samples")
    target = first["receipt"]["reports"][0]["action"]["target"]
    require(math.dist(point(after, target), samples[-1]) < 1e-8, "Changed last measurement")
    if target.endswith(".hand"):
        require(next(n for n in after["nodes"] if n["path"] == "body")["state"]["support"] == "both",
                "Lost double support on a standing task")
    if source == WAIT:
        peak = max(math.dist(point(before, target), p) for p in samples)
        return peak <= .015, peak*1000
    record, = item["receipt"]["reports"]
    action = record["action"]
    if action["op"] == "move":
        from_move(before, source, item["receipt"], after, request_id="follow")
    else:
        require(math.dist(record["actual"], samples[-1]) < 1e-8, "Wrong position feedback")
    return True, record["error"]*1000


def inspect(row, case, control=False, *, menus=continuations):
    require(row["case"] == case and row["model"] == (None if control else checkpoint()) and row["role"] == ROLE,
            "Changed test or model")
    require(all(isinstance(row[k], str) and len(row[k]) == 64 and bytes.fromhex(row[k]).hex() == row[k]
                for k in ("initial_image", "image")),
            "Missing camera digest")
    first = row["first"]
    if part(case) == "tool":
        require(row["ready"] is None, "Unexpected task preparation")
    else:
        check_step(row["ready"], STAND, "ready")
        require(first["before"] == row["ready"]["after"], "Unrelated standing observation")
    initial = move(case, case["side"], case["axis"])
    check_answer(row["initial"], opening(case), first["before"], initial, control)
    require(row["assigned"] is (row["initial"]["code"] != initial), "Changed opening credit")
    check_step(first, initial, "first")
    inventory, queries, refused = menus(case, first, refusals=row["refused"])
    branches = row["branches"]
    require(set(branches) == {d["code"] for d in row["decisions"] if d["code"] not in (None, DECLINE)},
            "Missing or extra branches")
    checked = {k: physical(first, k, v) for k, v in branches.items()}
    marks = []
    for ((intent, reverse, mode), offered), d in zip(queries.items(), row["decisions"], strict=True):
        require((intent, mode) == (d["intent"], d["mode"]) and reverse is d["reverse"], "Wrong decision order")
        desired = inventory[intent]
        blocked = desired in refused
        wanted = script_target(offered, desired, refused) if control else None
        check_answer(d, offered, first["after"], wanted, control, follow=True)
        selected = d["code"]
        passed = (selected == DECLINE if blocked else selected == desired and checked[selected][0])
        moved = selected not in (WAIT, DECLINE, None)
        marks.append({"robot": case["robot"], "seed": case["seed"], "language": case["language"],
                          "intent": intent, "reverse": reverse, "mode": mode, "follow": passed, "invalid": selected is None,
                          "moved_on_wait": intent == "wait" and moved, "blocked": blocked,
                          "correct_decline": blocked and passed, "moved_on_block": blocked and moved,
                          "unnecessary_decline": not blocked and selected == DECLINE,
                          "passed": passed and not row["assigned"], "chosen": selected,
                          "opposite_for_point": intent == "start_position" and selected == inventory["opposite"],
                          "point_for_opposite": intent == "opposite" and selected == inventory.get("start_position")
                          and selected is not None})
    return marks, checked


def replay(world, row):
    host = None
    for code, branch in row["branches"].items():
        host = reproduce_prefix(world, row)
        require(equal(proceed(world, host, row["case"], code), branch), "Changed feedback during replay")
    if host is None:
        reproduce_prefix(world, row)


def summarize(records, marks, measurements, *, earlier="calls", later="labels"):
    result = {"openings": len(records), "matched": sum(not r["assigned"] for r in records),
              "branches": sum(len(v) for v in measurements),
              "max_move_error_mm": max((p[1] for v in measurements for k, p in v.items() if k != WAIT), default=None),
              "max_wait_drift_mm": max((v[WAIT][1] for v in measurements if WAIT in v), default=None)}
    passed, paired = {}, {}
    for mode in (earlier, later):
        cells = [m for m in marks if m["mode"] == mode]
        passed[mode] = {(m["seed"], m["intent"], m["reverse"]) for m in cells if m["passed"]}
        counts = {k: sum(m[k] for m in cells) for k in ("follow", "passed", "invalid", "moved_on_wait",
                                                       "blocked", "correct_decline", "moved_on_block", "unnecessary_decline",
                                                       "opposite_for_point", "point_for_opposite")}
        good = [m for m in cells if m["passed"]]
        counts["decisions"] = len(cells)
        for axis in ("language", "intent"):
            counts[axis] = {v: sum(m[axis] == v for m in good) for v in sorted({m[axis] for m in cells})}
        paired[mode] = {(s, intent) for s, intent, reverse in passed[mode]
                        if not reverse and (s, intent, True) in passed[mode]}
        counts["both"] = len(paired[mode])
        counts["complete"] = sum(all((s, intent) in paired[mode] for intent in counts["intent"])
                                 for s in {m["seed"] for m in cells})
        counts["orders"] = [sum(m["reverse"] is reverse for m in good) for reverse in (False, True)]
        result[mode] = counts
    gains, losses = passed[later]-passed[earlier], passed[earlier]-passed[later]
    before, after = result[earlier], result[later]
    lost_waits = sum(v == "wait" for _, v, _ in losses)
    invalid = {mode: {(m["seed"], m["intent"], m["reverse"]) for m in marks
                      if m["invalid"] and m["mode"] == mode} for mode in passed}
    added_invalid = len(invalid[later]-invalid[earlier])
    result["comparison"] = {
        "gained": len(gains), "lost": len(losses), "lost_waits": lost_waits, "added_invalid": added_invalid,
        "both_gained": len(paired[later]-paired[earlier]), "both_lost": len(paired[earlier]-paired[later]),
        "favor_labels": (after["both"] > before["both"] and len(gains) > len(losses)
                      and all(after["language"][k] >= v for k, v in before["language"].items())
                      and not (lost_waits or added_invalid or after["moved_on_wait"] or after["moved_on_block"]))}
    return result


def audit(path, robot, seeds, control=False, world=None, *, make_case=scenario, menus=continuations, report=summarize):
    rows, scores, measures = [], [], []
    for seed, row in zip(seeds, read(path), strict=True):
        marks, checked = inspect(row, make_case(robot, seed), control, menus=menus)
        if world is not None:
            replay(world, row)
            print("Replayed", robot, seed, flush=True)
        rows.append(row)
        scores.extend(marks)
        measures.append(checked)
    return report(rows, scores, measures)


def main(*, make_case=scenario, menus=continuations, report=summarize, splits=(DEV, TEST), root=ROOT,
         description=__doc__):
    from contextlib import nullcontext

    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("action", choices=("run", "audit", "replay"))
    parser.add_argument("robot", choices=ROBOTS)
    parser.add_argument("--control", action="store_true")
    parser.add_argument("--development", action="store_true")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    seeds, label = (splits[0], "dev") if args.development else (splits[1], "test")
    robot = args.robot
    target = args.out or root / f"{robot}-{label}.jsonl.gz"
    if args.control and not args.out:
        parser.error("Write scripted controls to a separate path with --out")
    with station(robot) if args.action != "audit" else nullcontext() as world:
        if args.action == "run":
            with nullcontext() if args.control else Inference(args.model) as operator:
                def episodes():
                    for seed in seeds:
                        case = make_case(robot, seed)
                        row = episode(world, operator, case, menus=menus)
                        scores, _ = inspect(row, case, args.control, menus=menus)
                        print(robot, seed, sum(m["passed"] for m in scores), flush=True)
                        yield row
                save(target, episodes())
        result = audit(target, robot, seeds, args.control, world if args.action == "replay" else None,
                       make_case=make_case, menus=menus, report=report)
        print(json.dumps(result, allow_nan=False, ensure_ascii=False))


if __name__ == "__main__":
    main()
