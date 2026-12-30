"""Expand a validated program into a reviewable schedule of requested effects."""

import math
from itertools import zip_longest

from .language import DIRECTIONS


def _mm(point):
    return [round(v*1000, 6) for v in point]


def _effect(action):
    op = action["op"]
    out = dict(part=action["target"], action=op, ms=action["ms"])
    if "frame" in action:
        out["frame"] = action["frame"]
    if op in ("move", "step"):
        vector = [v*action["distance_m"] for v in DIRECTIONS[action["direction"]]]
        out.update(direction=action["direction"], delta_mm=_mm(vector))
    elif op == "curl":
        out["closed_pct"] = round(100*action["fraction"], 6)
    elif op == "clamp":
        out["effect"] = "close_and_measure_gap"
    elif op == "press":
        out.update(switch=action["ref"], hold_ms=action["hold_ms"], effect="press_and_release")
    elif op == "rotate":
        out.update(axis=action["axis"], degrees=round(math.degrees(action["angle_rad"]), 6))
    elif op == "go":
        if "ref" in action:
            out["xy_at_group_start"] = action["ref"]
        else:
            out["xy_mm"] = _mm(action["xy_m"])
    elif op in ("reach", "pose"):
        if "ref" in action:
            out["at_group_start"] = action["ref"]
        else:
            out["xyz_mm"] = _mm(action["position_m"])
        if op == "pose":
            out["xyzw"] = list(action["orientation_xyzw"])
        else:
            out["mode"] = action["mode"]
    elif op == "path":
        out["path"] = [dict(xyz_mm=_mm(point["position_m"]), ms=point["ms"]) for point in action["points"]]
    return out


def schedule(program):
    """Show goals only. Timing is nominal. No dispatch or model of achievable motion."""
    out, clock = [], 0
    for step in program["steps"]:
        if "wait_ms" in step:
            actions = [dict(action="wait", ms=step["wait_ms"])]
        else:
            actions = [_effect(a) for a in step["do"]]
        duration = max(a["ms"] for a in actions)
        out.append(dict(start_ms=clock, duration_ms=duration, actions=actions))
        clock += duration
    return out


def first_difference(actual, reference):
    """Compare two checked IR programs. Keep action order between groups only.

    Display values are rounded, so use the unrounded IR for equality. This is
    structural agreement, deliberately stricter than equality of end poses.
    """
    for step, (a, b) in enumerate(zip_longest(actual["steps"], reference["steps"])):
        if a is None or b is None:
            return dict(step=step, fields=["group_count"])
        if "wait_ms" in a or "wait_ms" in b:
            if a != b:
                return dict(step=step, fields=["wait_ms"])
            continue
        if len(a["do"]) != len(b["do"]):
            return dict(step=step, fields=["group_width"])
        left, right = (sorted(g["do"], key=lambda x: x["target"]) for g in (a, b))
        for x, y in zip(left, right):
            if x != y:
                fields = sorted(k for k in x.keys() | y.keys() if x.get(k) != y.get(k))
                return dict(step=step, fields=fields, target=x["target"], reference_target=y["target"])
    return None
