"""Render one device's compact calls. No task IDs, examples of full plans or evaluator access."""

import json

from rcl.compact import expand
from rcl.language import RCLError

from ..operator import mm

ROLE = """Operate this simulated robot through compact RCL. Write the next batch only, with no explanation.
Use the exact available calls. One action per line, in sequence. Substitute actual IDs and literal numbers.
Omit timing for the listed default. An explicit final duration needs an ms suffix and the listed tick grid.
Stay within remaining_ms. The simulation pauses for each decision. Observe the result before correcting.
Motion success does not prove object motion. Check measured locations. Retain the last gripper setting while moving.
If the instruction is complete, hold with wait_ms(N) using the remaining time as a bare integer N."""

EFFECT = {
    "move_mm": "relative to current tool, one direction word and positive distance in mm",
    "reach": "move tool directly to named point, preserving grip",
    "reach_mm": "absolute world XYZ, three numbers in mm",
    "offset_mm": "point ID plus XYZ offset in mm at this observation",
    "curl_pct": "set closure at current tool, 0 fully open, 100 fully closed",
    "sweep": "push or strike an object horizontally towards a target, run this call alone",
    "approach": "go above the named point then descend onto it, preserving grip",
    "clamp": "close gripper in place until obstructed and keep gripping, no translation",
    "pick": "open, approach the named object from above, clamp and lift, run alone",
    "place": "carry to the named target, open the gripper and release there, run alone",
}

NOTES = {
    "contact": "A gripper needs clearance around an object before closing. Check alignment at its center. "
               "A blocked jaw can still miss. A carry needs vertical clearance. Releasing lets gravity act.",
    "clock": "A rejected batch uses a decision but no physical time. Avoid spending the rest of the clock "
             "on motion if the current measured state already satisfies the request.",
    "short": "Issue one action per observation. A single action has no extra separators.",
    "literals": "Each example is an independent call. Write the full dotted name and replace only literal values.",
    "names": "Use the named-point calls when possible.",
    "alone": "Never put a solo call in the same batch as another line or wait.",
    "state": "Inspect the measured relation between the tool, objects and targets before issuing another batch.",
}


def system(edits=()):
    return "\n".join([ROLE]+[NOTES[k] for k in edits])


def samples(verb, cap, scene):
    """Independent literal examples instantiated by parameter type, never by the request."""
    keys = sorted(scene["objects"])
    if verb == "sweep":
        for a in keys:
            for b in keys:
                if scene["objects"][a]["role"] == "object" and scene["objects"][b]["role"] == "target":
                    yield f"{a},{b}"
    if verb in ("reach", "approach", "pick", "place"):
        yield from keys
    if verb == "offset_mm":
        for k in keys:
            yield f"{k},0,0,80"
    if verb == "move_mm":
        for direction in ("up", "down", "left", "forward"):
            if direction in cap["directions"]:
                yield f"{direction},80"
    if verb == "curl_pct":
        yield "0"
        yield "100"


def cards(tree, menu, edits):
    nodes = {n["path"]: n for n in tree["nodes"]}
    scene = tree["scene"]
    result = {}
    for path, call in sorted(menu["calls"].items()):
        node, verb = path.rsplit(".", 1)
        cap = (nodes[node]["handling"] if call["op"] == "sequence" else nodes[node]["actions"][call["op"]])
        duration = call["ms"]
        if "names" in edits and verb in ("offset_mm", "reach_mm") and scene["objects"]:
            continue
        if "clock" in edits and duration > scene["remaining_ms"]:
            if "timing" in call or cap["min_ms"] > scene["remaining_ms"]:
                continue
        text = EFFECT[verb]
        if verb == "move_mm":
            text += " ("+", ".join(cap["directions"])+")"
        if "alone" in edits and call.get("batch") == "alone":
            text = "SOLO. "+text
        entry = dict(effect=text, ms=duration)
        if "timing" in call:
            entry["fixed"] = True
        if "clock" in edits and duration > scene["remaining_ms"]:
            entry["explicit_ms_required"] = [cap["min_ms"], scene["remaining_ms"]]
        if "literals" in edits:
            examples = []
            for args in samples(verb, cap, scene):
                example = f"{path}({args})"
                try:
                    expand(example, tree)
                except RCLError:
                    continue
                examples.append(example)
            if examples:
                entry["examples"] = examples[:4]
        result[call["signature"]] = entry
    return result


def view(tree, menu, text, history, limit, edits):
    scene = tree["scene"]
    points = scene["objects"]
    tool = scene["sites"]["tool"]["position_m"]
    data = dict(instruction=text, remaining_ms=scene["remaining_ms"], tick_ms=scene["tick_ms"],
                decisions_left=limit-len(history), tool_mm=mm(tool),
                points={k: dict(role=v["role"], xyz_mm=mm(v["position_m"])) for k, v in points.items()})
    for node in tree["nodes"]:
        if node["role"] == "gripper":
            data["closed_percent"] = round(100*node["state"]["fraction"], 1)
            if "gap_m" in node["state"]:
                data["jaw_gap_mm"] = round(node["state"]["gap_m"]*1000, 2)
    if "state" in edits:
        data["point_minus_tool_mm"] = {k: mm([v-w for v, w in zip(o["position_m"], tool)])
                                       for k, o in points.items()}
        data["target_minus_object_mm"] = {
            f"{b}-{a}": mm([v-w for v, w in zip(goal["position_m"], item["position_m"])])
            for a, item in points.items() for b, goal in points.items()
            if goal["role"] == "target" and item["role"] == "object"}
    data["available_calls"] = cards(tree, menu, edits)
    if "clock" in edits:
        data["hold_to_end"] = f'wait_ms({scene["remaining_ms"]})'
    data["previous"] = history[-2:]
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
