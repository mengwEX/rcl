"""Gap-based clamp measurements. A stable aperture cannot identify a grasped object."""

import math


def _distance(x):
    return type(x) in (float, int) and math.isfinite(x) and x >= 0


def check_clamp(node, cap, tick):
    lo, hi, drift, window = (cap[k] for k in ("min_gap_m", "max_gap_m", "max_drift_m", "settle_ms"))
    if (node["role"] != "gripper" or not _distance(node["state"].get("gap_m"))
            or not all(_distance(v) for v in (lo, hi, drift)) or not 0 < lo < hi
            or drift >= hi-lo or type(window) is not int or window % tick or not tick <= window <= cap["min_ms"]):
        raise ValueError("Invalid clamp limits, gripper state or sample window")


def measure_stall(samples, ms, tick, cap):
    """Require a contiguous suffix, including the first sample of the interval."""
    if (not isinstance(samples, (list, tuple)) or len(samples) != 1+ms//tick
            or not all(_distance(x) for x in samples)):
        raise ValueError("Expected a gap at onset and after every clamp tick")
    lo = hi = samples[-1]
    count = 0
    for gap in reversed(samples):
        lo, hi = min(lo, gap), max(hi, gap)
        if lo < cap["min_gap_m"] or hi > cap["max_gap_m"] or hi-lo > cap["max_drift_m"]:
            break
        count += 1
    return max(0, count-1)*tick, list(samples)
