"""Instantiated, timing-filtered calls for named manipulation. No task routing or action selection."""

import json

from rcl.checker import validate
from rcl.compact import expand
from rcl.language import RCLError, compile_rcl

from ..operator import mm
from .fetch_limits import preflight

SHORT = dict(gripper="tool.gripper", lift_mm=100, delivery="reach", retreat_mm=0, capture_m=.022)
TABLE = dict(SHORT, delivery="approach", retreat_mm=100)

SYSTEM = """Operate the simulated robot via RCL. Read the instruction and measured positions.
Copy exactly one complete call from the current menu. No explanation or code block.
A successful command tells you about the arm. Recheck the object before continuing.
The gripper maintains its setting during travel. Waiting holds the current target."""
MEANINGS = {
    "pick": "open, approach from above, clamp this cube and lift it",
    "place": "carry and release the load at this target",
    "sweep": "push or strike this object along the table toward that target",
    "reach": "go straight to the named point, keeping any load in the gripper",
    "approach": "descend from above at this point, preserving the gripper setting",
    "clamp": "close the jaws where they are",
    "curl_pct": "open the gripper here",
}
HINTS = {
    "held": "To hold an object at a raised point, reach that point while gripping. Place releases the load.",
    "single": "Reply with only the characters of one call. Never append a second call or a wait.",
    "loading": "Pick includes opening before contact and lifting. A direct reach alone will not grasp anything.",
    "contact": "Sweep already includes approach and contact. Do not position the arm separately before a sweep.",
    "names": "Copy literal point names and call names as written in the menu.",
    "history": "Use the entire list of attempted commands to avoid repeating a completed step.",
    "finish": "Once the instruction is satisfied, use the remaining wait to end the episode.",
    "vision": "Read the letter closest to each colored cube or pad in the initial view. Keep those identities.",
    "focus": "Use the short list of complete operations. Each pick or place requires a fresh observation.",
    "load": "Read the nearby object ID and jaw gap before deciding whether to carry, release or try again.",
    "effects": "Approach and reach alone never pick up a free cube. Pick includes moving, closing and lifting. "
               "Place opens and releases. To keep a load raised, use reach while holding. "
               "For a sideways push or a strike use sweep, which includes contact.",
    "priority": "Check the complete operations at the top of the menu before low-level arm movements.",
    "shortlist": "Choose a complete operation when one fits. Pick lifts. Place releases. Reach keeps the load.",
    "source": "Return only one line from the RCL section. Include its complete dotted name.",
    "progress": "Inspect the distance from each object to each target. Do not keep moving an object already in place.",
}


def system(edits=()):
    return "\n".join([SYSTEM]+[HINTS[k] for k in edits])


def identifiers(verb, points):
    keys = sorted(points)
    objects = [k for k in keys if points[k]["role"] == "object"]
    targets = [k for k in keys if points[k]["role"] == "target"]
    if verb == "sweep":
        for a in objects:
            for b in targets:
                yield a+","+b
    if verb == "pick":
        yield from objects
    if verb == "place":
        yield from targets
    if verb in ("approach", "reach"):
        yield from keys
    if verb == "clamp":
        yield ""
    if verb == "curl_pct":
        yield "0"


def options(tree, menu, edits):
    scene = tree["scene"]
    result = []
    focused = "focus" in edits and any(spec["op"] == "sequence" for spec in menu["calls"].values())
    for path, spec in sorted(menu["calls"].items()):
        verb = path.rsplit(".", 1)[1]
        if focused and verb not in ("pick", "place", "reach"):
            continue
        if verb not in MEANINGS or spec["ms"] > scene["remaining_ms"]:
            continue
        calls = []
        for args in identifiers(verb, scene["objects"]):
            source = f"{path}({args})"
            try:
                program = compile_rcl(expand(source, tree))
                validate(program, tree)
                preflight(tree, program)
            except RCLError:
                continue
            calls.append(source)
        if calls:
            result.append(dict(calls=calls, effect=MEANINGS[verb], ms=spec["ms"]))
    def name(group):
        return group["calls"][0].split("(")[0].rsplit(".", 1)[-1]
    complete = {"pick", "place", "sweep"}
    if "priority" in edits:
        result.sort(key=lambda g: name(g) not in complete)
    if "shortlist" in edits and any(name(g) in complete for g in result):
        selected = [g for g in result if name(g) in complete]
        if any(name(g) == "place" for g in selected):
            # A carry without release must remain an explicit option at every registered target.
            targets = {k for k, v in scene["objects"].items() if v["role"] == "target"}
            for g in result:
                if name(g) == "reach":
                    calls = [s for s in g["calls"] if s.split("(")[1][:-1] in targets]
                    if calls:
                        selected.append(dict(g, calls=calls))
        result = selected
    if scene["remaining_ms"]:
        dt = min(10000, scene["remaining_ms"])
        dt -= dt % scene["tick_ms"]
        if dt:
            result.append(dict(calls=[f"wait_ms({dt})"], effect="hold the last command", ms=dt))
    return result


def view(tree, menu, text, history, limit, edits=()):
    scene = tree["scene"]
    obs = dict(instruction=text, remaining_ms=scene["remaining_ms"], decisions_left=limit-len(history),
               tool_mm=mm(scene["sites"]["tool"]["position_m"]),
               points={k: dict(role=v["role"], xyz_mm=mm(v["position_m"])) for k, v in scene["objects"].items()})
    for node in tree["nodes"]:
        if node["role"] == "gripper":
            obs["jaw_gap_mm"] = round(1000*node["state"]["gap_m"], 2)
    if "history" in edits:
        obs["log"] = [[h["program"], h["status"]] for h in history]
    if "progress" in edits:
        import math
        pts = scene["objects"]
        obs["object_to_target_mm"] = {
            a: {b: round(1000*math.dist(v["position_m"], u["position_m"]), 1)
                for b, u in pts.items() if u["role"] == "target"}
            for a, v in pts.items() if v["role"] == "object"}
    if "load" in edits:
        from rcl.handling import nearby
        for node in tree["nodes"]:
            if "handling" in node:
                obs["objects_within_gripper_radius_when_obstructed"] = nearby(tree, node)
    obs["previous"] = history[-2:]
    offers = options(tree, menu, edits)
    if "source" in edits:
        obs["effects"] = {o["calls"][0].split("(")[0]: dict(ms=o["ms"], effect=o["effect"]) for o in offers}
        lines = [call for group in offers for call in group["calls"]]
        return json.dumps(obs, ensure_ascii=False, separators=(",", ":"), allow_nan=False)+"\nRCL\n"+"\n".join(lines)
    obs["menu"] = offers
    return json.dumps(obs, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
