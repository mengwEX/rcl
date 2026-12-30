"""Contact-arm shorthands assembled only from explicitly calibrated ordinary actions."""

import math

from .language import MAX_MS, NAME, RCLError
from .profiles import CONTACT_PROFILE
from .sweep import approach

VERBS = {"pick": "object", "place": "target"}
FIELDS = {"gripper", "lift_mm", "delivery", "retreat_mm", "capture_m"}


def capabilities(tree, node):
    """Validate cross-node dependencies and return the time and lock sets of each stage."""
    from .compact import default_duration
    spec = node["handling"]
    tool = node["path"]
    if (tree["profile"] != CONTACT_PROFILE or node["role"] != "tool" or
            tool not in tree["scene"]["sites"] or not isinstance(spec, dict) or set(spec)-{"pickup_column"} != FIELDS):
        raise ValueError("Handling requires a measured contact-arm tool and explicit calibration")
    if "pickup_column" in spec:
        column = spec["pickup_column"]
        if (not isinstance(column, dict) or set(column) != {"radius_m", "height_m"} or
                not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in column.values())):
            raise ValueError("Pickup column requires a positive radius and height in metres")
    grip = next((n for n in tree["nodes"] if n["path"] == spec["gripper"]), None)
    if grip is None or grip["role"] != "gripper" or not grip["path"].startswith(tool+"."):
        raise ValueError("Unknown or unrelated gripper")
    actions, fingers = node["actions"], grip["actions"]
    release = spec["delivery"]
    if release not in ("reach", "approach"):
        raise ValueError("Unknown delivery path")
    keys = ["move", "path"]+(["reach"] if release == "reach" else [])
    if (not all(actions.get(k, {}).get("enabled") for k in keys)
            or not all(fingers.get(k, {}).get("enabled") for k in ("clamp", "curl"))
            or "approach" not in actions["path"] or "up" not in actions["move"]["directions"]
            or actions["move"]["frame"] != "body" or fingers["curl"]["min_fraction"] != 0):
        raise ValueError("Handling requires enabled lift, approach, open, close and delivery actions")
    lift, retreat, radius = spec["lift_mm"], spec["retreat_mm"], spec["capture_m"]
    if not (type(lift) is int and type(retreat) is int and 0 < lift <= 999999 and 0 <= retreat <= 999999
            and max(lift, retreat)/1000 <= actions["move"]["max_m"] and
            type(radius) in (int, float) and math.isfinite(radius) and 0 < radius < lift/1000):
        raise ValueError("Invalid lift, retreat or object proximity calibration")
    tick = tree["scene"]["tick_ms"]
    caps = {k: actions[k] for k in keys} | {k: fingers[k] for k in ("curl", "clamp")}
    times = {k: default_duration(cap, tick) for k, cap in caps.items()}
    times["path"] = sum(actions["path"]["approach"]["segments_ms"])
    stages = {"pick": ["curl", "path", "clamp", "move"],
              "place": ["path" if release == "approach" else "reach", "curl"]+(["move"] if retreat else [])}
    for ops in stages.values():
        if sum(times[op] for op in ops) > MAX_MS:
            raise ValueError("Handling sequence exceeds a single batch")
    return grip, caps, times, stages


def nearby(tree, node):
    """Aperture plus proximity is a dispatch guard. It cannot identify physical contact."""
    grip, caps, _, _ = capabilities(tree, node)
    gap = grip["state"]["gap_m"]
    if not caps["clamp"]["min_gap_m"] <= gap <= caps["clamp"]["max_gap_m"]:
        return []
    scene = tree["scene"]
    xyz = scene["sites"][node["path"]]["position_m"]
    return sorted(k for k, obj in scene["objects"].items() if obj["role"] == "object" and
                  math.dist(obj["position_m"], xyz) <= node["handling"]["capture_m"])


def obstructions(positions, name, column):
    """Other object centers in a closed vertical cylinder starting at this object."""
    p = positions[name]
    return sorted(k for k, q in positions.items()
                  if k != name and 0 <= q[2]-p[2] <= column["height_m"]
                  and math.dist(q[:2], p[:2]) <= column["radius_m"])


def pickup_access(tree, node):
    """None means uninstrumented. An empty list for an ID means no observed point blocks this pick."""
    capabilities(tree, node)
    column = node["handling"].get("pickup_column")
    if column is None:
        return None
    positions = {k: obj["position_m"] for k, obj in tree["scene"]["objects"].items() if obj["role"] == "object"}
    return {k: obstructions(positions, k, column) for k in sorted(positions)}


def calls(tree, node):
    grip, caps, times, stages = capabilities(tree, node)
    gap = grip["state"]["gap_m"]
    blocked = caps["clamp"]["min_gap_m"] <= gap <= caps["clamp"]["max_gap_m"]
    if blocked and len(nearby(tree, node)) != 1:
        return {}
    verb = "place" if blocked else "pick"
    key = node["path"]+"."+verb
    ops = stages[verb]
    locks = sorted({v for op in ops for v in caps[op]["locks"]})
    return {key: dict(op="sequence", args=[VERBS[verb]], signature=f"{key}({VERBS[verb]})",
                      steps=ops, locks=locks, ms=sum(times[k] for k in ops), timing="fixed", batch="alone")}


def lower(tree, node, verb, args, duration):
    tool = node["path"]
    entry = calls(tree, node).get(tool+"."+verb)
    if not entry:
        raise RCLError("PRECONDITION", "Reobserve aperture and nearby objects before handling", target=tool)
    if len(args) != 1 or not NAME.fullmatch(args[0]):
        raise RCLError("ARITY", f"Expected {entry['signature']}", target=tool)
    if duration is not None and int(duration[:-2]) != entry["ms"]:
        raise RCLError("LIMIT", "Use the advertised sequence duration or omit it", target=tool)
    ref, = args
    obj = tree["scene"]["objects"].get(ref)
    if obj is None:
        raise RCLError("NO_REFERENCE", f"Unknown scene object {ref}")
    if obj["role"] != VERBS[verb]:
        raise RCLError("ROLE", f"{verb} needs a named {VERBS[verb]}", target=tool)
    if verb == "pick" and "pickup_column" in node["handling"]:
        blockers = pickup_access(tree, node)[ref]
        if blockers:
            raise RCLError("BLOCKED", "Another object is in the pickup column", target=ref, blocked_by=blockers)
    if verb == "place" and obj.get("anchor", {}).get("object") in nearby(tree, node):
        raise RCLError("SELF_REFERENCE", "Cannot place a load on a point attached to itself", target=ref)
    return _geometry(tree, node, verb, ref)


def _geometry(tree, node, verb, ref):
    """Static geometry for preflight. Only lower() admits a call on the current observation."""
    tool = node["path"]
    spec = node["handling"]
    grip, caps, times, stages = capabilities(tree, node)
    parts = []
    for op in stages[verb]:
        ms = str(times[op])+"ms"
        if op == "path":
            parts.append(approach(tree["scene"], tool, caps[op], ref, ms))
        elif op == "reach":
            mode = "" if "track" in caps[op]["modes"] else ",linear"
            parts.append(f"{tool}.reach({ref}{mode},{ms})")
        elif op == "move":
            height = spec["lift_mm" if verb == "pick" else "retreat_mm"]
            parts.append(f"{tool}.move(up,{height}mm,body,{ms})")
        elif op == "curl":
            parts.append(f"{grip['path']}.curl(0%,{ms})")
        else:
            parts.append(f"{grip['path']}.clamp({ms})")
    return ".".join(parts)
