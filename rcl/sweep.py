"""Snapshot-bound, horizontal geometric stroke. Always lower to a measured Core path."""

import math
from decimal import ROUND_HALF_EVEN, Decimal

from .language import RCLError

FIELDS = {"approach_m", "stop_m", "lift_m", "offset_m", "plane_tolerance_m", "segments_ms"}


def check_sweep(spec, path_cap, tick):
    """Check a trusted device calibration before making the shorthand available."""
    if (not isinstance(spec, dict) or spec.keys()-{"route"} != FIELDS or
            spec.get("route", "over") not in ("over", "flank")):
        raise ValueError("Incomplete sweep calibration")
    offset, times = spec["offset_m"], spec["segments_ms"]
    if not isinstance(offset, list) or len(offset) != 3:
        raise ValueError("Expected a calibrated XYZ offset")
    distances = [spec[k] for k in ("approach_m", "stop_m", "lift_m", "plane_tolerance_m")]
    if not all(type(x) in (int, float) and math.isfinite(x) for x in distances+offset):
        raise ValueError("Expected finite sweep distances")
    a, b, c, d = distances
    if not (a > b >= 0 and c > 0 and d >= 0):
        raise ValueError("Expected positive clearance and approach greater than stopping distance")
    if (path_cap["max_points"] < 4 or not isinstance(times, list) or len(times) != 4 or
            any(type(x) is not int or x < path_cap["min_segment_ms"] or x % tick for x in times)
            or not path_cap["min_ms"] <= sum(times) <= path_cap["max_ms"]):
        raise ValueError("Invalid four-segment sweep timing")


def _quantity(number):
    if not math.isfinite(number) or abs(number) >= 1000:
        raise RCLError("RANGE", "Sweep coordinate outside source range")
    value = (Decimal(str(number))*1000).quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN)
    return (format(value, "f").rstrip("0").rstrip(".") if value else "0")+"mm"


def stroke(scene, target, cap, source, dest, ms):
    """Resolve public points at preflight. No lookup by task, robot or object name."""
    spec = cap["sweep"]
    check_sweep(spec, cap, scene["tick_ms"])
    if int(ms[:-2]) != sum(spec["segments_ms"]):
        raise RCLError("LIMIT", "Use the advertised sweep duration or omit it", target=target)
    objects = scene["objects"]
    for ref in (source, dest):
        if ref not in objects:
            raise RCLError("NO_REFERENCE", f"Unknown scene object {ref}")
    if objects[source]["role"] != "object" or objects[dest]["role"] != "target":
        raise RCLError("ROLE", "Expected a movable object followed by a target", target=target)
    start, end = (objects[r]["position_m"] for r in (source, dest))
    if abs(start[2]-end[2]) > spec["plane_tolerance_m"]:
        raise RCLError("PLANE", "Sweep requires points on the same working plane", target=target)
    dx, dy = end[0]-start[0], end[1]-start[1]
    length = math.hypot(dx, dy)
    if length < 1e-6:
        raise RCLError("DIRECTION", "Coincident points have no sweep direction", target=target)
    ox, oy, oz = spec["offset_m"]
    z = start[2]+oz
    tool = scene["sites"][target]["position_m"]
    top = max(z+spec["lift_m"], tool[2])

    def behind(point, distance, height):
        return [point[0]+ox-dx/length*distance, point[1]+oy-dy/length*distance, height]

    pts = [[tool[0], tool[1], top], behind(start, spec["approach_m"], top),
           behind(start, spec["approach_m"], z), behind(end, spec["stop_m"], z)]
    if spec.get("route") == "flank":
        # Approach from the nearer end of a line perpendicular to the stroke.
        side = dx*(tool[1]-start[1])-dy*(tool[0]-start[0])
        width = spec["approach_m"] * (1 if side >= 0 else -1)
        pts[0] = [pts[1][0]-width*dy/length, pts[1][1]+width*dx/length, top]
    fields = []
    for i, (coords, duration) in enumerate(zip(pts, spec["segments_ms"])):
        xyz = ",".join(_quantity(x) for x in coords)
        fields.append(("to" if i == 3 else "via")+f"({xyz},{duration}ms)")
    return f"{target}.path(world,"+",".join(fields)+")"
