"""Client-side histories of measured tags. No past observation authorizes a future dispatch."""

import re
from collections import deque
from dataclasses import dataclass

from .conformance import check_tree
from .language import NAME, RCLError, check_source

REMEMBER = re.compile(r"remember\(([a-z][a-z0-9_]*)\)")
MAX_SCANS = 8
MAX_CHANNELS = 32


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


@dataclass(frozen=True)
class ChannelReading:
    """Categorical sensor measurements kept separate from addressable scene points."""

    context: tuple
    snapshot: str
    tick: int
    observations: tuple
    rgb: str

    def public(self):
        return dict(snapshot=self.snapshot, tick=self.tick, rgb=self.rgb, channels=dict(self.observations))


def channels(tree, values, *, rgb):
    """Copy a registered frame's labels. A missing measurement is None, never a prior value."""
    context = _context(tree)
    if not isinstance(rgb, str) or not re.fullmatch(r"[a-f0-9]{64}", rgb):
        raise RCLError("INPUT", "Expected the RGB frame digest")
    if not isinstance(values, dict) or not 1 <= len(values) <= MAX_CHANNELS:
        raise RCLError("INPUT", "Expected one to 32 named sensor values")
    for name, value in values.items():
        if not isinstance(name, str) or len(name) > 32 or not NAME.fullmatch(name) or (
            value is not None and (not isinstance(value, str) or len(value) > 32 or not NAME.fullmatch(value))
        ):
            raise RCLError("INPUT", "Use short identifiers and null for unknown readings")
    return ChannelReading(context, tree["snapshot"], tree["scene"]["tick"], tuple(sorted(values.items())), rgb)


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
        if (not isinstance(entry, (Reading, ChannelReading)) or entry.context != context or not last <= entry.tick <= now or
                (entry.snapshot == tree["snapshot"] and entry.tick != now)):
            raise RCLError("STALE", "Invalid observation sequence or device")
        last = entry.tick
        data = entry.public()
        data["age_ms"] = (now-entry.tick)*step
        result.append(data)
    return list(result)
