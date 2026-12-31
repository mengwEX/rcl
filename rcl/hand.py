"""Snapshot-local finger direction names. Only the device selects the axes."""

from .language import DIRECTIONS, RCLError

NAMES = ("toward_palm", "toward_back", "away_from_middle")


def direction_names(node, op, cap):
    """Validate an optional finger map and return a detached copy."""
    if "direction_names" not in cap:
        return {}
    names = cap["direction_names"]
    if (node["role"] != "finger" or op != "move" or cap.get("frame") != "hand" or "min_m" not in cap
            or not isinstance(names, dict) or not names or not names.keys() <= set(NAMES)
            or any(not isinstance(v, str) or v not in DIRECTIONS or v not in cap.get("directions", [])
                   for v in names.values())):
        raise RCLError("DIRECTION", "Finger names need enabled hand axes and distance bounds")
    axes = {k: DIRECTIONS[v] for k, v in names.items()}
    palm, back, spread = (axes.get(k) for k in NAMES)
    if palm and back and tuple(-v for v in palm) != back:
        raise RCLError("DIRECTION", "Palm and back must be opposite directions")
    if spread and any(axis and sum(x*y for x, y in zip(axis, spread)) for axis in (palm, back)):
        raise RCLError("DIRECTION", "The transverse direction must be perpendicular to the palm normal")
    return dict(names)
