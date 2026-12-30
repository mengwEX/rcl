"""Choose a hand using the measured scene. Only the generated program selects a side."""

import json
import math

from rcl.checker import validate
from rcl.compact import catalog, expand
from rcl.language import RCLError, compile_rcl

from ..operator import mm
from ..report import require
from . import push, push_study
from .calibration import strict
from .evidence import audit_turns

ROLE = """Control this simulated humanoid via compact RCL. Copy one complete call. No explanation.
Choose an available hand. A sweep approaches the box from behind, lowers the hand and strokes the box toward the goal.
One stroke uses the whole body. Observe the new box position before trying again.
If the box is at the goal or another stroke will not fit, use the offered wait to hold the target.
Hand motion alone does not guarantee object motion. Coordinates are in world millimetres."""
AXIS = """In the body frame, positive Y points to the robot's left and negative Y to its right.
Use the measured displacement to decide which hand can start behind the box for this push."""
LINES = """Return only one line from the section headed RCL. Include the complete function name.
Never copy a JSON object, quotation marks or timing metadata."""
PATHS = """The approach distances estimate each hand's travel to the position behind the box.
Prefer a feasible short approach. Inspect the box after moving and reconsider the hand if necessary."""


def instruction(seed):
    if seed % 2:
        return "把桌上的 box 推到 goal，别把它推下桌。自己选一只可用的手。观察箱子的位置，必要时再推。"
    return ("Push box to goal on the table without knocking it off. Choose an available hand. "
            "Observe where the box goes and push again if needed.")


def role(axis):
    return ROLE+("\n"+AXIS if axis else "")


def message(tree, menu, text, history, *, reverse=False, axis=False):
    scene = tree["scene"]
    objects = scene["objects"]
    dt = scene["remaining_ms"]
    available = []
    for key, spec in sorted(menu["calls"].items(), reverse=reverse):
        if key.endswith(".sweep") and spec["ms"] <= dt:
            available.append(dict(call=key+"(box,goal)", ms=spec["ms"]))
    offered = available+[dict(call=f"wait_ms({dt})", ms=dt)]
    data = dict(instruction=text, remaining_ms=dt, decisions_left=push.LIMIT-len(history),
                positions_mm={k: mm(v["position_m"]) for k, v in objects.items()},
                hands_mm={k: mm(v["position_m"]) for k, v in scene["sites"].items()},
                table_height_mm=900, box_side_mm=200, goal_radius_mm=50, calls=offered, previous=history[-2:])
    if axis:
        angle = scene["body_yaw_rad"]
        x, y, z = (b-a for a, b in zip(objects["box"]["position_m"], objects["goal"]["position_m"]))
        c, s = math.cos(angle), math.sin(angle)
        data["goal_minus_box_in_body_mm"] = mm([x*c+y*s, y*c-x*s, z])
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def estimate(source, tree):
    """Length through the first two via points in the actual device-specific preflight path."""
    try:
        program = compile_rcl(expand(source, tree))
        validate(program, tree)
    except RCLError as exc:
        return dict(error=exc.detail["code"])
    step = program["steps"][0]["do"][0]
    start = tree["scene"]["sites"][step["target"]]["position_m"]
    p, q = (point["position_m"] for point in step["points"][:2])
    return dict(approach_mm=round((math.dist(start, p)+math.dist(p, q))*1000, 1))


def lines(tree, menu, text, history, *, reverse, distances):
    state = json.loads(message(tree, menu, text, history, reverse=reverse))
    calls = state.pop("calls")
    state["stroke_ms"] = {k["call"].split("(")[0]: k["ms"] for k in calls if ".sweep(" in k["call"]}
    if distances:
        state["previews"] = {k["call"].split(".hand.")[0]: estimate(k["call"], tree)
                             for k in calls if ".sweep(" in k["call"]}
    return (json.dumps(state, separators=(",", ":"), ensure_ascii=False, allow_nan=False)+
            "\nRCL\n"+"\n".join(k["call"] for k in calls))


def interface(seed, method):
    if method in ("lines", "lines_reverse", "paths", "paths_reverse"):
        distances = method.startswith("paths")
        def literal(*items):
            return lines(*items, reverse=method.endswith("_reverse"), distances=distances)
        return instruction(seed), ROLE+"\n"+LINES+("\n"+PATHS if distances else ""), literal
    def build(*items):
        return message(*items, reverse=method == "reverse", axis=method == "axis")
    return instruction(seed), role(method == "axis"), build


def contacts(o):
    return o.get("left_contact_ticks", o["hand_contact_ticks"]), o.get("right_contact_ticks", 0)


def selection(row):
    """Conservative credit only when the batch moved a single hand and that hand touched the box."""
    sides = []
    selected = False
    previous = (0, 0)
    for t in row["turns"]:
        receipt = t.get("receipt")
        if not receipt:
            continue
        current = contacts(receipt["episode"])
        require(all(b >= a for a, b in zip(previous, current)), "Contact counter decreased")
        moved = {r["action"]["target"] for r in receipt["reports"]}
        if len(moved) == 1:
            side = moved.pop()
            if side in ("left.hand", "right.hand"):
                sides.append(side)
                i = int(side == "right.hand")
                selected |= current[i] > previous[i]
        previous = current
    return dict(sides=sides, matched=selected, matched_win=selected and strict(row["outcome"]))


def audit(row, robot, seed, method, opts, sim=None, pixels=False):
    request, system, build = interface(seed, method)
    require((row["robot"], row["seed"], row["instruction"]) == (robot, seed, request), "Wrong humanoid")
    first = row["turns"][0]["tree"]
    require(first["robot"] == robot+"-push-v0" and first["scene"]["remaining_ms"] == 10000,
            "Unexpected Push starting state")
    dual = opts.get("two_hands", False)
    for tree in [t["tree"] for t in row["turns"]]+[row["end"]]:
        nodes = {n["path"]: n["actions"] for n in tree["nodes"]}
        for side in ("left.hand", "right.hand"):
            expected = opts["sweep"] if side == "left.hand" or dual else None
            require(nodes[side].get("path", {}).get("sweep") == expected, "Wrong hand calibration")
    photo = None
    if sim:
        sim.reset(seed)
        if pixels:
            from rcl.sim.camera import capture
            def photo():
                return capture(sim)

    def view(tree, history):
        return build(tree, catalog(tree), request, history)

    audit_turns(row, system, push.LIMIT, view, push.feedback, push.repeated, sim, photo)
    o = row["outcome"]
    start, end = first["scene"]["objects"], row["end"]["scene"]
    left, right = contacts(o)
    require(o["seed"] == seed and o["task"] == "push" and o["ticks"] == end["tick"] and
            o["initial_box_m"] == start["box"]["position_m"] and o["goal_m"] == start["goal"]["position_m"]
            and o["final_box_m"] == end["objects"]["box"]["position_m"] and
            o["started_in_goal"] == (o["initial_m"] < .05) and o["success_bar"] == 700 and
            o["passed"] == ((o["episode_return"] >= 700) if (o["truncated"] or o["terminated"]) else None)
            and ("left_contact_ticks" in o) == ("right_contact_ticks" in o) == dual
            and 0 <= max(left, right) <= o["hand_contact_ticks"] <= min(o["ticks"], left+right), "Push result drift")
    receipts = [t["receipt"] for t in row["turns"] if "receipt" in t]
    require(receipts[-1]["episode"] == o if receipts else o["ticks"] == 0, "Wrong final receipt")
    selection(row)
    if sim:
        require(o == sim.episode.summary(), "Push physics changed")


def metrics(rows):
    scores = push_study.metrics(rows)
    data = [r for r in rows if not r["outcome"]["started_in_goal"]]
    moves = [selection(r) for r in data]
    return dict(**scores,
                left_first=sum(x["sides"][:1] == ["left.hand"] for x in moves),
                right_first=sum(x["sides"][:1] == ["right.hand"] for x in moves),
                switched=sum(len(set(x["sides"])) > 1 for x in moves),
                left_contact=sum(contacts(r["outcome"])[0] > 0 for r in data),
                right_contact=sum(contacts(r["outcome"])[1] > 0 for r in data),
                matched_contact=sum(x["matched"] for x in moves),
                matched_wins=sum(x["matched_win"] for x in moves))
