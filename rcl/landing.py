"""Check a step from paired ankle positions and independent floor contacts."""

import math
from copy import deepcopy
from itertools import groupby

from .language import DIRECTIONS

FEET = ("left.foot", "right.foot")


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def validate(cap, tick):
    spec = cap["landing"]
    if (not isinstance(spec, dict) or set(spec) != {
            "min_swing_ms", "settle_ms", "min_lift_m", "max_drift_m"} or
            cap["frame"] != "body" or any(DIRECTIONS[d][2] for d in cap["directions"]) or
            cap.get("min_m", 0) <= cap["tolerance_m"] * 2):
        raise ValueError("Landing needs a body step with a resolvable minimum displacement")
    times = [spec["min_swing_ms"], spec["settle_ms"]]
    if (any(type(ms) is not int or ms <= 0 or ms % tick for ms in times)
            or sum(times) + 2*tick > cap["min_ms"] or
            any(not _number(spec[k]) or spec[k] <= 0 for k in ("min_lift_m", "max_drift_m"))):
        raise ValueError("Invalid landing calibration or insufficient samples")


def _frame(row):
    if not isinstance(row, dict) or set(row) != {"left_m", "right_m", "left_contact", "right_contact"}:
        raise ValueError("Missing ankle or contact sample")
    for side in ("left", "right"):
        p = row[side + "_m"]
        if (not isinstance(p, list) or len(p) != 3 or not all(map(_number, p)) or
                type(row[side + "_contact"]) is not bool):
            raise ValueError("Invalid ankle or contact sample")


def check_boundary(trace, tree, *, start):
    """Compare the two independent scene readings at a known group boundary."""
    row = trace["samples"][0 if start else -1]
    scene = tree["scene"]
    if start and trace["yaw_rad"] != scene["body_yaw_rad"]:
        raise ValueError("Step basis changed")
    nodes = {node["path"]: node for node in tree["nodes"]}
    if start and nodes["body"]["state"].get("support") != "both":
        raise ValueError("A measured step requires double support")
    for path in FEET:
        side = path.split(".")[0]
        if (row[side + "_m"] != scene["sites"][path]["position_m"] or
                row[side + "_contact"] is not nodes[path]["state"]["contact"]):
            raise ValueError("Step samples differ from the observed feet")


def report(step, action, cap, tick, trace):
    """An endpoint reached by sliding, dragging the other foot or falling is insufficient."""
    distance, tolerance = action["distance_m"], cap["tolerance_m"]
    axis = DIRECTIONS[action["direction"]]
    goal = [a*distance for a in axis]
    result = dict(step=step, action=action, goal=goal, actual=None, error=None,
                  unit="m", tolerance=tolerance, status="failed")
    if trace is None:
        return result
    if (not isinstance(trace, dict) or set(trace) != {"yaw_rad", "samples"} or not _number(trace["yaw_rad"])
            or not isinstance(trace["samples"], list) or len(trace["samples"]) != 1 + action["ms"] // tick):
        raise ValueError("Expected both ankles from onset through every step tick")
    rows = trace["samples"]
    for row in rows:
        _frame(row)
    side = action["target"].split(".")[0]
    other = "left" if side == "right" else "right"
    moving, stance = side + "_m", other + "_m"
    touches = side + "_contact"
    if not rows[0][touches] or not rows[0][other + "_contact"]:
        raise ValueError("Step must start in double support")
    c, s = math.cos(trace["yaw_rad"]), math.sin(trace["yaw_rad"])

    def relative(row):
        x, y, z = (b-a for a, b in zip(rows[0][moving], row[moving]))
        return [c*x+s*y, c*y-s*x, z]

    # Count intervals bounded by two measured samples. A single instant never
    # proves a duration. Never combine separate hops into one swing.
    spec = cap["landing"]
    drift = max(math.dist(row[stance], rows[0][stance]) for row in rows)
    supported = all(row[other + "_contact"] for row in rows)
    settled = 0
    for row in reversed(rows):
        if not (row[touches] and row[other + "_contact"] and math.dist(goal, relative(row)) <= tolerance):
            break
        settled += 1
    settle_ms = max(0, settled-1)*tick
    swings = []
    for grounded, segment in groupby(rows, key=lambda row: row[touches]):
        if not grounded:
            points = [relative(row) for row in segment]
            travel = sum(d*(b-a) for d, a, b in zip(axis, points[0], points[-1]))
            swings.append(dict(swing_ms=(len(points)-1)*tick, lift_m=max(p[2] for p in points), travel_m=travel))
    carried = any(r["swing_ms"] >= spec["min_swing_ms"] and r["lift_m"] >= spec["min_lift_m"]
                  and r["travel_m"] >= distance-tolerance for r in swings)
    actual = relative(rows[-1])
    if not all(map(_number, [*actual, drift, *(x for r in swings for x in r.values())])):
        raise ValueError("Non-finite step measurement")
    result.update(actual=actual, error=math.dist(goal, actual), foot_trace=deepcopy(trace),
                  landing=dict(supported=supported, drift_m=drift, settle_ms=settle_ms, swings=swings))
    if supported and drift <= spec["max_drift_m"] and carried and settle_ms >= spec["settle_ms"]:
        result["status"] = "succeeded"
    return result
