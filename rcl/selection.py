"""A client's numbered choices refer to a single observation. The device receives ordinary compact calls."""

import math
import re
from dataclasses import dataclass, field

from . import script, transfer
from .conformance import check_tree
from .language import NAME, RCLError, check_source

SELECT = re.compile(r"select\(([1-9][0-9]{0,2})\)")
MAX_CHOICES = 128


@dataclass(frozen=True)
class Menu:
    """Retain the offered menu locally until the operator answers, including its exact row order."""

    snapshot: str
    tool: str
    slots: int
    reversed_order: bool
    calls: tuple
    observation: str = field(repr=False)

    def rows(self):
        return [{"id": i, "source": src} for i, src in enumerate(self.calls, 1)]

    def bind(self, answer, tree, *, slots, literal=False):
        check_source(answer)
        if (self.snapshot != tree.get("snapshot") or type(slots) is not int or slots != self.slots or
                self.observation != transfer._encode(tree)):
            raise RCLError("STALE", "Selection requires the original observation and budget")
        raw = answer.strip()
        if literal:
            if raw not in self.calls:
                raise RCLError("NO_CHOICE", "Copy exactly one available source")
            index = self.calls.index(raw)+1
        else:
            match = SELECT.fullmatch(raw)
            if not match:
                raise RCLError("SYNTAX", "Use exactly select(n) with one positive row number")
            index = int(match[1])
            if index > len(self.calls):
                raise RCLError("NO_CHOICE", "No such row in this observation")
        return index, self.calls[index-1]

    def dispatch(self, answer, tree, slots, request, *, literal=False):
        try:
            index, source = self.bind(answer, tree, slots=slots, literal=literal)
            if self != transfers(tree, self.tool, slots=slots, reverse=self.reversed_order):
                raise RCLError("STALE", "Offered rows no longer match this observation")
        except RCLError as exc:
            return dict(status="rejected", error=exc.detail, preview=None, legs=[])
        result = yield from script.dispatch(source, tree, slots, request)
        result.update(selected=index, bound=source)
        return result


def transfers(tree, tool, *, slots, reverse=False):
    """Offer individual transfers to different positions and a bounded wait, without any goal information."""
    check_tree(tree)
    if type(slots) is not int or slots < 1:
        raise RCLError("BUDGET", "Selection needs at least one dispatch slot")
    if type(tool) is not str or not all(NAME.fullmatch(p) for p in tool.split(".")):
        raise RCLError("SYNTAX", "Expected a handling tool path")
    if type(reverse) is not bool:
        raise ValueError("Expected a boolean order flag")
    _, node, _ = transfer._device(tree, tool, ())
    radius = node["handling"]["capture_m"]
    points = tree["scene"]["objects"]
    keys = sorted(points)
    calls = []
    if slots >= 2:
        for load in keys:
            if points[load]["role"] != "object":
                continue
            start = points[load]["position_m"]
            for goal in keys:
                target = points[goal]
                if target["role"] != "target" or math.dist(start, target["position_m"]) <= radius:
                    continue
                source = f"{tool}.transfer({load},{goal})"
                try:
                    transfer.prepare(source, tree, slots=slots)
                except RCLError:
                    continue
                calls.append(source)
                if len(calls) > MAX_CHOICES:
                    raise RCLError("BUDGET", "Too many choices for a single menu")
    try:
        script.prepare(script.REST, tree, slots=slots)
    except RCLError:
        pass
    else:
        calls.append(script.REST)
    if len(calls) > MAX_CHOICES:
        raise RCLError("BUDGET", "Too many choices for a single menu")
    if reverse:
        calls.reverse()
    return Menu(tree["snapshot"], tool, slots, reverse, tuple(calls), transfer._encode(tree))
