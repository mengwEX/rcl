"""Finite, client-side press rules. A new measured release and sensor reading gate every series."""

import re
from dataclasses import dataclass, replace
from itertools import product

from . import channel_holds, holds, memory
from .checker import validate
from .compact import expand
from .language import MAX_MS, RCLError, check_source, compile_rcl
from .selection import MAX_CHOICES
from .transfer import _encode, _measured

CALL = re.compile(r"scan\(([a-z0-9_,]+)\)")


def _device(tree, switch):
    context = memory._context(tree)
    node = next((n for n in tree["nodes"] if n["path"] == switch.path.rsplit(".", 1)[0]), None)
    if not node or "press" not in node["actions"] or node["state"]["switches"].get(switch.target, True):
        raise RCLError("SCAN_STOP", "The switch must be present and released")
    site = tree["scene"]["sites"][node["path"]]["site"]
    return _encode((context, site, node["actions"]["press"]))


@dataclass(frozen=True)
class Offer:
    switch: holds.HoldForm
    channels: tuple
    labels: tuple
    limit: int
    available_ms: int

    def public(self):
        return dict(self.switch.public(), channels=list(self.channels), labels=list(self.labels), max_scans=self.limit)

    def signature(self, repeat, *, reverse=False):
        """Describe the exact choices for one repeat count without listing their Cartesian product."""
        if type(repeat) is not int or not 1 <= repeat <= self.limit:
            raise RCLError("BUDGET", "Choose an offered scan count")
        if type(reverse) is not bool:
            raise RCLError("INPUT", "Expected a boolean order flag")
        # The reservation depends on the maximum duration, so the remaining fields are independent.
        times = [t for t in self.switch.choices if self._fits(repeat, t)]
        if not times:
            raise RCLError("BUDGET", "No scan of this length fits the remaining clock")
        direction = -1 if reverse else 1
        args, fields = [str(repeat)], {}
        for i in range(1, self.switch.count+1):
            name = f"channel{i}"
            args.append("{"+name+"}")
            fields[name] = list(self.channels[::direction])
        for label in self.labels:
            name = label+"_ms"
            args.extend([label, "{"+name+"}"])
            fields[name] = times[::direction]
        return dict(template="scan("+",".join(args)+")", fields=fields)

    def choices(self):
        """Optional bounded menu. Do not silently discard valid choices to make a menu fit."""
        switch = self.switch
        n = self.limit * len(self.channels)**switch.count * len(switch.choices)**len(self.labels)
        if n > MAX_CHOICES:
            raise RCLError("BUDGET", "Show the signature instead of enumerating this many alternatives")
        rows = []
        for repeat in range(1, self.limit+1):
            for channels in product(self.channels, repeat=switch.count):
                for times in product(switch.choices, repeat=len(self.labels)):
                    args = [str(repeat), *channels]
                    for label, ms in zip(self.labels, times):
                        args += [label, str(ms)]
                    if self._fits(repeat, max(times)):
                        rows.append("scan("+",".join(args)+")")
        return rows

    def _fits(self, repeat, longest):
        duration = self.switch.count*(self.switch.overhead_ms+longest)
        return duration <= MAX_MS and repeat*duration <= self.available_ms

    def prepare(self, answer, tree):
        check_source(answer)
        switch = self.switch
        if self != offer(tree, switch.path, switch.target, switch.count, self.channels, self.labels, self.limit):
            raise RCLError("STALE", "The scan form belongs to a different observation")
        match = CALL.fullmatch(answer.strip())
        if not match:
            raise RCLError("SYNTAX", "Use scan(count,channels...,label,ms,...)")
        args = match[1].split(",")
        if len(args) != 1+switch.count+2*len(self.labels):
            raise RCLError("ARITY", "Specify a count, one channel per position and all label durations")
        repeat, *names = args[:1+switch.count]
        if not holds.DECIMAL.fullmatch(repeat) or int(repeat) > self.limit:
            raise RCLError("BUDGET", "Select a positive number of scans within the offered budget")
        if any(name not in self.channels for name in names):
            raise RCLError("NO_REFERENCE", "Select registered channels")
        mapping = args[1+switch.count:]
        if tuple(mapping[::2]) != self.labels:
            raise RCLError("SYNTAX", "Supply each label once in the offered order")
        if any(not holds.DECIMAL.fullmatch(ms) or int(ms) not in switch.choices for ms in mapping[1::2]):
            raise RCLError("LIMIT", "Choose an offered duration for every label")
        if not self._fits(int(repeat), max(map(int, mapping[1::2]))):
            raise RCLError("BUDGET", "Reserve time for the longest outcome before starting")
        lines = [f"{i} now.{name}" for i, name in enumerate(names, 1)]
        lines.extend(f"{label} {ms}" for label, ms in zip(self.labels, mapping[1::2]))
        return Plan(self, _device(tree, switch), int(repeat), "\n".join(lines), switch.observation,
                    (tree["snapshot"],))


def offer(tree, path, target, width, channels, labels, limit):
    switch = holds.offer(tree, path, target, width)
    if (type(limit) is not int or not 1 <= limit <= memory.MAX_SCANS or
            type(tree["scene"]["remaining_ms"]) is not int):
        raise RCLError("BUDGET", "Use a finite clock and one to eight scans")
    for values in (channels, labels):
        if (not isinstance(values, (list, tuple)) or not 1 <= len(values) <= memory.MAX_CHANNELS or
                not all(channel_holds._name(k) for k in values) or len(set(values)) != len(values)):
            raise RCLError("INPUT", "Use distinct channel names and distinct measurement labels")
    return Offer(switch, tuple(channels), tuple(labels), limit, tree["scene"]["remaining_ms"])


@dataclass(frozen=True)
class Plan:
    form: Offer
    device: str
    remaining: int
    rule: str
    observation: str
    seen: tuple
    requests: tuple = ()

    def bind(self, tree, reading):
        if self.remaining <= 0:
            raise RCLError("BUDGET", "No more scans in this program")
        if (self.observation != _encode(tree) or not isinstance(reading, memory.ChannelReading) or
                tuple(k for k, _ in reading.observations) != tuple(sorted(self.form.channels))):
            raise RCLError("STALE", "Expected all channels at the current observation")
        s = self.form.switch
        scope = channel_holds.offer(tree, s.path, s.target, s.count, {"now": reading}, self.form.labels)
        return scope.bind(self.rule, tree)

    def advance(self, before, reading, request_id, receipt, after):
        """Validate the complete active and contact sample sequences before enabling another read."""
        source = self.bind(before, reading)
        program = compile_rcl(expand(source, before))
        duration = validate(program, before)
        s = self.form.switch
        if (not isinstance(receipt, dict) or receipt.get("status") != "succeeded" or
                not isinstance(request_id, str) or not request_id or receipt.get("request_id") != request_id
                or request_id in self.requests):
            raise RCLError("SCAN_STOP", "A matching successful receipt is required after each series")
        try:
            device = _device(after, s)
        except RCLError:
            raise
        except (TypeError, ValueError, KeyError) as exc:
            raise RCLError("STALE", "A valid measured device observation is required") from exc
        current, observed = before["scene"], after["scene"]
        if (receipt.get("before") != before["snapshot"] or receipt.get("after") != after["snapshot"]
                or after["snapshot"] in self.seen or type(receipt.get("elapsed_ms")) is not int
                or receipt["elapsed_ms"] != duration
                or (observed["tick"]-current["tick"])*current["tick_ms"] != duration
                or observed["remaining_ms"] != current["remaining_ms"]-duration or
                self.device != device):
            raise RCLError("STALE", "Observation, clock or switch changed")
        reports = receipt.get("reports")
        if (not isinstance(reports, list) or len(reports) != len(program["steps"]) or
                not all(_measured(before, i, step["do"][0], r)
                        for i, (step, r) in enumerate(zip(program["steps"], reports)))):
            raise RCLError("SCAN_STOP", "Missing or inconsistent press evidence")
        if self.remaining > 1:
            holds.offer(after, s.path, s.target, s.count)
        return replace(self, remaining=self.remaining-1, observation=_encode(after), seen=self.seen+(after["snapshot"],),
                       requests=self.requests+(request_id,))
