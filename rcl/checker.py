"""Validate compiler output against a trusted capability snapshot."""

from .language import RCLError, budget
from .press import check_press


def _conflict(first, second):
    return (first == "body" or second == "body" or
            (first + ".").startswith(second + ".") or
            (second + ".").startswith(first + "."))


def check_group(actions, nodes, step, scene=None):
    held = []
    for action in actions:
        path, op = action["target"], action["op"]
        node = nodes.get(path)
        where = {"step": step, "target": path, "op": op}
        if node is None:
            raise RCLError("NO_TARGET", f"No node {path}", **where)
        cap = node["actions"].get(op)
        if cap is None:
            raise RCLError("UNSUPPORTED", f"{path} does not support {op}", **where)
        if not cap["enabled"]:
            raise RCLError("DISABLED", cap["reason"], **where)
        if "frame" in action and action["frame"] != cap["frame"]:
            raise RCLError("FRAME", f'Expected frame {cap["frame"]}', **where)
        if "direction" in action and action["direction"] not in cap["directions"]:
            raise RCLError("DIRECTION", "Direction unavailable", **where)
        if "axis" in action and action["axis"] not in cap["axes"]:
            raise RCLError("AXIS", "Axis unavailable", **where)
        if not cap["min_ms"] <= action["ms"] <= cap["max_ms"]:
            raise RCLError("LIMIT", "Duration outside advertised range", **where)
        if op in ("move", "step"):
            if op == "step" and nodes["body"]["state"].get("support") != "both":
                raise RCLError("DISABLED", "Stepping requires double support", **where)
            if action["distance_m"] < cap.get("min_m", 0):
                raise RCLError("LIMIT", "Distance below min_m", **where)
            if action["distance_m"] > cap["max_m"]:
                raise RCLError("LIMIT", "Distance exceeds max_m", **where)
        elif op == "rotate":
            if abs(action["angle_rad"]) > cap["max_rad"]:
                raise RCLError("LIMIT", "Angle exceeds max_rad", **where)
        elif op == "path":
            if not 2 <= len(action["points"]) <= cap["max_points"]:
                raise RCLError("LIMIT", "Path length outside limits", **where)
            if action["ms"] != sum(p["ms"] for p in action["points"]):
                raise RCLError("LIMIT", "Path time differs from segment sum", **where)
            for index, point in enumerate(action["points"]):
                if point["ms"] < cap["min_segment_ms"]:
                    raise RCLError("LIMIT", "Path segment too short", point=index, **where)
                if not all(lo <= x <= hi for lo, x, hi in zip(
                        cap["low_m"], point["position_m"], cap["high_m"])):
                    raise RCLError("LIMIT", "Point outside workspace", point=index, **where)
        elif op == "press":
            if len(actions) != 1:
                if (len(actions) != 2 or "pair_skew_ms" not in cap or
                        any(a["op"] != "press" or a["ms"] != action["ms"] or
                            a["hold_ms"] != action["hold_ms"] for a in actions) or
                        actions[0]["ref"] == actions[1]["ref"] or actions[0]["target"] == actions[1]["target"]):
                    raise RCLError("CONFLICT", "Paired presses require distinct tools and switches with equal times",
                                   **where)
                try:
                    check_press(node, cap, scene)
                except (KeyError, ValueError, TypeError) as exc:
                    raise RCLError("CONFLICT", "Missing contact or timing support for paired presses", **where) from exc
            if action["ref"] not in cap["refs"]:
                raise RCLError("NO_REFERENCE", "Switch is not registered for this tool", **where)
            if node["state"]["switches"][action["ref"]]:
                raise RCLError("DISABLED", "Cannot press an active switch", **where)
            if action["hold_ms"] not in cap["holds_ms"] or action["ms"] != cap["overhead_ms"]+action["hold_ms"]:
                raise RCLError("LIMIT", "Expected an advertised hold and its complete press duration", **where)
        elif op == "go":
            point = action.get("xy_m")
            if "ref" in action:
                obj = (scene or {}).get("objects", {}).get(action["ref"])
                if obj is None:
                    raise RCLError("NO_REFERENCE", "Unknown navigation point", **where)
                if obj["role"] != "target":
                    raise RCLError("ROLE", "Expected a target for base travel", **where)
                point = obj["position_m"][:2]
            if not all(lo <= x <= hi for lo, x, hi in zip(cap["low_xy_m"], point, cap["high_xy_m"])):
                raise RCLError("LIMIT", "Base destination outside world workspace", **where)
        elif op in ("pose", "reach"):
            if op == "reach" and action["mode"] not in cap["modes"]:
                raise RCLError("UNSUPPORTED", "Unavailable trajectory mode", **where)
            point = action.get("position_m")
            if "ref" in action:
                objects = (scene or {}).get("objects", {})
                if action["ref"] not in objects:
                    raise RCLError("NO_REFERENCE", "Unknown scene object", **where)
                point = objects[action["ref"]]["position_m"]
            if not all(lo <= x <= hi for lo, x, hi in zip(cap["low_m"], point, cap["high_m"])):
                raise RCLError("LIMIT", "Target outside world workspace", **where)
        elif op == "curl" and not cap["min_fraction"] <= action["fraction"] <= cap["max_fraction"]:
            raise RCLError("LIMIT", "Closure outside advertised range", **where)
        elif op == "clamp" and any(other["ms"] > action["ms"] for other in actions):
            raise RCLError("LIMIT", "Clamp must end at the group boundary", **where)
        for lock in cap["locks"]:
            if any(_conflict(lock, other) for other in held):
                raise RCLError("CONFLICT", f"Resource conflict on {lock}", **where)
        held.extend(cap["locks"])


def check_clock(program, planned_ms, scene):
    """Shared discrete-time contract. A continuous session can omit its deadline."""
    remaining, tick = scene["remaining_ms"], scene["tick_ms"]
    if remaining == 0:
        raise RCLError("EPISODE_ENDED", "Reset before starting another episode")
    if remaining is not None and planned_ms > remaining:
        raise RCLError("BUDGET", "Program exceeds remaining episode time")
    for i, group in enumerate(program["steps"]):
        durations = ([a["ms"] for a in group["do"]] if "do" in group
                     else [group["wait_ms"]])
        durations.extend(p["ms"] for a in group.get("do", []) for p in a.get("points", []))
        if any(ms % tick for ms in durations):
            raise RCLError("TIME_GRID", f"Use multiples of {tick}ms", step=i)


def validate(program, tree):
    """Check the entire batch before dispatching anything."""
    if program["profile"] != tree["profile"]:
        raise RCLError("PROFILE", "Profile mismatch")
    elapsed = budget(program["steps"])
    nodes = {node["path"]: node for node in tree["nodes"]}
    for i, step in enumerate(program["steps"]):
        if "do" in step:
            check_group(step["do"], nodes, i, tree.get("scene"))
    if "scene" in tree and "tick_ms" in tree["scene"]:
        check_clock(program, elapsed, tree["scene"])
    return elapsed
