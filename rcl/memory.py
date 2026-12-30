"""Client-side histories of measured tags. No past observation authorizes a future dispatch."""

import re
from collections import deque
from dataclasses import dataclass

from .conformance import check_tree
from .language import RCLError, check_source

REMEMBER = re.compile(r"remember\(([a-z][a-z0-9_]*)\)")
MAX_SCANS = 8


def _context(tree):
    check_tree(tree)
    s = tree.get("scene")
    if not s:
        raise RCLError("UNSUPPORTED", "Tag history requires an observed scene")
    return tree["robot"], tree["profile"], s["frame"], s["tick_ms"]


@dataclass(frozen=True)
class Reading:
    context: tuple
    snapshot: str
    tick: int
    observations: tuple

    def public(self):
        return dict(snapshot=self.snapshot, tick=self.tick,
                    points=[dict(id=name, role=role, tags=list(tags)) for name, role, tags in self.observations])


def scan(tree, *, source=None):
    """Record one complete scan, including an empty one, or one explicitly named tagged point."""
    context = _context(tree)
    points = tree["scene"]["objects"]
    if source is not None:
        check_source(source)
        match = REMEMBER.fullmatch(source.strip())
        if not match:
            raise RCLError("SYNTAX", "Expected remember(id) on its own")
        name = match[1]
        if name not in points:
            raise RCLError("NO_REFERENCE", "Unknown observation point", target=name)
        if not points[name].get("tags"):
            raise RCLError("NO_TAG", "No measured tags at this point", target=name)
        points = {name: points[name]}
    observed = tuple((name, p["role"], tuple(sorted(p["tags"]))) for name, p in sorted(points.items()) if p.get("tags"))
    return Reading(context, tree["snapshot"], tree["scene"]["tick"], observed)


def recall(readings, tree, *, window=MAX_SCANS):
    """Return historical facts only. The caller owns their episode and discards them on reset."""
    context = _context(tree)
    if type(window) is not int or not 0 <= window <= MAX_SCANS:
        raise RCLError("BUDGET", "Recall window must be from zero to eight scans")
    now, step = tree["scene"]["tick"], tree["scene"]["tick_ms"]
    result, last = deque(maxlen=window), -1
    for entry in readings:
        if (not isinstance(entry, Reading) or entry.context != context or not last <= entry.tick <= now or
                (entry.snapshot == tree["snapshot"] and entry.tick != now)):
            raise RCLError("STALE", "Invalid observation sequence or device")
        last = entry.tick
        data = entry.public()
        data["age_ms"] = (now-entry.tick)*step
        result.append(data)
    return list(result)
