"""An opt-in switch form. Resolve categorical measurements only after RUA supplies a complete map."""

import re
from dataclasses import dataclass

from . import holds, memory
from .language import NAME, RCLError, check_source


@dataclass(frozen=True)
class ChannelForm:
    switch: holds.HoldForm
    readings: tuple
    labels: tuple
    frames_by_position: tuple = ()

    def public(self):
        result = dict(self.switch.public(), selectors={
            frame+"."+name: value for frame, reading in self.readings for name, value in reading.observations
        }, labels=list(self.labels))
        if self.frames_by_position:
            result["frames_by_position"] = list(self.frames_by_position)
        return result

    def sources(self):
        return {name: dict(snapshot=value.snapshot, tick=value.tick, rgb=value.rgb) for name, value in self.readings}

    def line_choices(self):
        """One list of complete field spellings per position or label. Never hide a missing channel."""
        positions = [[f"{i} {frame}.{name}" for frame, sample in self.readings
                      if not self.frames_by_position or frame == self.frames_by_position[i-1]
                      for name, _ in sample.observations] for i in range(1, self.switch.count+1)]
        durations = [[f"{label} {ms}" for ms in self.switch.choices] for label in self.labels]
        return positions+durations

    def signature(self, *, reverse=False):
        """Give each selector one argument and each label its own duration field."""
        if type(reverse) is not bool:
            raise RCLError("INPUT", "Expected a boolean order flag")
        args, fields = [self.switch.target], {}
        order = -1 if reverse else 1
        for i, row in enumerate(self.line_choices()[:self.switch.count], 1):
            key = f"selector{i}"
            args.append("{"+key+"}")
            fields[key] = [option.split(" ", 1)[1] for option in row[::order]]
        for label in self.labels:
            key = label+"_ms"
            args.extend([label, "{"+key+"}"])
            fields[key] = list(self.switch.choices[::order])
        name = self.switch.path.removesuffix("_ms")+"_by"
        return dict(template=name+"("+",".join(args)+")", fields=fields)

    def bind_call(self, answer, tree):
        """Use argument order as the position. Validate the same complete form before dispatch."""
        check_source(answer)
        name = self.switch.path.removesuffix("_ms")+"_by"
        match = re.fullmatch(re.escape(name)+r"\(([a-z0-9_.,]+)\)", answer.strip(" \r\t\n"))
        if not match:
            raise RCLError("SYNTAX", "Use the offered press_by call with no internal whitespace")
        target, *args = match[1].split(",")
        width = self.switch.count
        if target != self.switch.target:
            raise RCLError("NO_REFERENCE", "Use the offered switch")
        if len(args) != width+2*len(self.labels) or not all(args):
            raise RCLError("ARITY", "Supply one selector per hold and each label with a duration")
        if tuple(args[width::2]) != self.labels:
            raise RCLError("SYNTAX", "Supply each label once in the offered order")
        numbered = [f"{i} {ref}" for i, ref in enumerate(args[:width], 1)]
        return self.bind("\n".join(numbered+[" ".join(args[width:])]), tree)

    def bind(self, answer, tree):
        """Parse the whole form, even unused map entries. Missing readings have no default."""
        check_source(answer)
        switch = self.switch
        if self != offer(tree, switch.path, switch.target, switch.count, dict(self.readings), self.labels,
                         frames_by_position=self.frames_by_position or None):
            raise RCLError("STALE", "Use the original switch observation and channel readings")
        fields = re.split(r"[ \t\r\n]+", answer.strip(" \t\r\n"))
        if len(fields) != 2*(switch.count+len(self.labels)):
            raise RCLError("ARITY", "Supply all numbered selectors and each label with its hold time")
        pairs = list(zip(fields[::2], fields[1::2]))
        times = {}
        for key, ms in pairs[switch.count:]:
            if key not in self.labels or key in times or not holds.DECIMAL.fullmatch(ms):
                raise RCLError("SYNTAX", "Use each label once with bare integer milliseconds")
            if int(ms) not in switch.choices:
                raise RCLError("LIMIT", "Hold duration was not offered")
            times[key] = ms
        values = self.public()["selectors"]
        resolved = []
        for i, (pos, ref) in enumerate(pairs[:switch.count], 1):
            if pos != str(i):
                raise RCLError("SYNTAX", "Expected ascending positions")
            if ref not in values:
                raise RCLError("NO_REFERENCE", "Unknown measurement selector", target=ref)
            if self.frames_by_position and ref.split(".")[0] != self.frames_by_position[i-1]:
                raise RCLError("WRONG_FRAME", "Select a channel from the frame for this position", target=ref)
            if values[ref] is None:
                raise RCLError("NO_READING", "The selected channel has no reading", target=ref)
            resolved.append(pos+" "+times[values[ref]])
        return switch.bind("\n".join(resolved), tree)


def _name(value):
    return isinstance(value, str) and len(value) <= 32 and NAME.fullmatch(value)


def offer(tree, path, target, count, frames, labels, *, frames_by_position=None):
    """Frames are a client-owned, chronological subset of the current episode ending at this snapshot."""
    switch = holds.offer(tree, path, target, count)
    if (not isinstance(labels, (tuple, list)) or not 1 <= len(labels) <= memory.MAX_CHANNELS
            or not all(map(_name, labels)) or len(set(labels)) != len(labels)):
        raise RCLError("INPUT", "Use distinct sensor labels")
    if (not isinstance(frames, dict) or not 1 <= len(frames) <= memory.MAX_SCANS or not all(map(_name, frames))
            or not all(isinstance(r, memory.ChannelReading) for r in frames.values())):
        raise RCLError("INPUT", "Expected named channel readings")
    entries = tuple(frames.items())
    if frames_by_position is not None and (
            not isinstance(frames_by_position, (list, tuple)) or len(frames_by_position) != count or
            not all(isinstance(k, str) and k in frames for k in frames_by_position)):
        raise RCLError("INPUT", "Name one registered frame per press position")
    memory.recall(frames.values(), tree)
    previous = -1
    snapshots = set()
    for _, r in entries:
        if (not isinstance(r.snapshot, str) or not r.snapshot or type(r.tick) is not int or
                r.observations != memory.channels(tree, dict(r.observations), rgb=r.rgb).observations):
            raise RCLError("INPUT", "Expected a registered channel measurement")
        if r.tick <= previous or r.snapshot in snapshots:
            raise RCLError("STALE", "Use distinct observations in strictly increasing time order")
        if any(v is not None and v not in labels for _, v in r.observations):
            raise RCLError("INPUT", "Measurement outside the offered labels")
        previous = r.tick
        snapshots.add(r.snapshot)
    if entries[-1][1].snapshot != tree["snapshot"]:
        raise RCLError("STALE", "The last measurement must be current")
    return ChannelForm(switch, entries, tuple(labels), tuple(frames_by_position or ()))
