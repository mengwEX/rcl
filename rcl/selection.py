"""A client's choices refer to a single observation. The device receives ordinary compact calls."""

import math
import re
from dataclasses import dataclass, field

from . import script, transfer
from .conformance import check_tree
from .language import NAME, RCLError, check_source

SELECT = re.compile(r"select\(([1-9][0-9]{0,2})\)")
MAX_CHOICES = 128
MAX_FIELDS = 16
FIELD_SELECTION = re.compile(r"select\(([1-9][0-9]{0,2}(?:,[1-9][0-9]{0,2})*)\)")
TRANSFER_DECISION = re.compile(r"select\((transfer|wait)\)")


@dataclass(frozen=True)
class Repair:
    """One new answer on an unchanged rejection. The original parser must still check the result."""

    fields: tuple
    slots: int
    observation: str = field(repr=False)

    def rows(self, *, literal=False):
        if type(literal) is not bool:
            raise RCLError("INPUT", "Choose one answer format")
        if literal:
            return [list(options) for options in self.fields]
        return [{str(i): text for i, text in enumerate(options, 1)} for options in self.fields]

    def _fresh(self, tree, slots):
        if type(slots) is not int or slots != self.slots or transfer._encode(tree) != self.observation:
            raise RCLError("STALE", "Use the original repair observation and remaining budget")

    def transfer_gap(self, answer, tree, *, slots):
        """Describe missing pairs in a rejected literal transfer without adding any arguments."""
        check_source(answer)
        self._fresh(tree, slots)
        if len(self.fields) != 1:
            return None
        try:
            partial = transfer.prepare(answer, tree, slots=slots)
        except RCLError:
            return None
        n = len(partial.pairs)
        lengths = set()
        for option in self.fields[0]:
            if not option.startswith(partial.tool + ".transfer("):
                continue
            try:
                plan = transfer.prepare(option, tree, slots=slots)
            except RCLError:
                continue
            if plan.pairs == partial.pairs:
                # The same complete pairs with different spacing or quoting
                # may have failed literal selection for a different reason.
                return None
            if plan.pairs[:n] == partial.pairs:
                lengths.add(len(plan.pairs))
        if lengths:
            return {"code": "INCOMPLETE_TRANSFER", "supplied_pairs": n,
                        "next_pair": n+1, "offered_pair_counts": sorted(lengths)}
        return None

    def transfer_choices(self, tree, *, slots):
        """Name a preflighted transfer and the original wait, independent of display order."""
        self._fresh(tree, slots)
        if len(self.fields) != 1 or len(self.fields[0]) != 2 or script.REST not in self.fields[0]:
            raise RCLError("PRECONDITION", "Offer exactly one transfer and wait_remaining()")
        result = {}
        for line in self.fields[0]:
            if line == script.REST:
                result["wait"] = line
            else:
                transfer.prepare(line, tree, slots=slots)
                result["transfer"] = line
        return result

    def bind_transfer(self, answer, tree, *, slots):
        """Resolve an explicit named decision. Never infer the missing pairs from a draft."""
        check_source(answer)
        choices = self.transfer_choices(tree, slots=slots)
        match = TRANSFER_DECISION.fullmatch(answer.strip())
        if not match:
            raise RCLError("SYNTAX", "Use select(transfer) or select(wait)")
        return choices[match[1]]

    def bind(self, answer, tree, *, slots, literal=False):
        check_source(answer)
        if type(literal) is not bool:
            raise RCLError("INPUT", "Choose one answer format")
        self._fresh(tree, slots)
        if literal:
            lines = answer.strip().split("\n")
        else:
            match = FIELD_SELECTION.fullmatch(answer.strip())
            if not match:
                raise RCLError("SYNTAX", "Use select with one positive index per field, separated by commas")
            lines = match[1].split(",")
        if len(lines) != len(self.fields):
            raise RCLError("ARITY", "Choose exactly one option in each field")
        source = []
        for i, (value, options) in enumerate(zip(lines, self.fields), 1):
            if literal and value in options:
                source.append(value)
            elif not literal and int(value) <= len(options):
                source.append(options[int(value)-1])
            else:
                raise RCLError("NO_CHOICE", "Choose one of the offered options", target=str(i))
        return "\n".join(source)


def repair(tree, before, rejection, fields, *, slots):
    """Build from client-owned trees, a preflight rejection and fresh options. Never dispatch here."""
    check_tree(tree)
    if not isinstance(before, dict) or transfer._encode(before) != transfer._encode(tree):
        raise RCLError("STALE", "A repair requires the same observation as the rejected input")
    if (not isinstance(rejection, dict) or rejection.get("status") != "rejected" or rejection.get("legs") or
            not isinstance(rejection.get("error"), dict) or not rejection["error"].get("code") or
            any(k in rejection for k in ("receipt", "elapsed_ms", "reports", "request_id", "after"))):
        raise RCLError("PRECONDITION", "Only a rejection before dispatch can open a repair")
    if type(slots) is not int or slots < 1:
        raise RCLError("BUDGET", "A repair requires an available attempt")
    if not isinstance(fields, (list, tuple)) or not 1 <= len(fields) <= MAX_FIELDS:
        raise RCLError("INPUT", "Expected a bounded list of fields")
    choices = []
    for options in fields:
        if not isinstance(options, (list, tuple)) or not 1 <= len(options) <= MAX_CHOICES:
            raise RCLError("INPUT", "Each field needs a bounded list of alternatives")
        for text in options:
            check_source(text)
            if not text or text != text.strip() or not text.isprintable():
                raise RCLError("INPUT", "Expected a single nonempty line per alternative")
        if len(set(options)) != len(options):
            raise RCLError("INPUT", "Alternatives within a field must be distinct")
        choices.append(tuple(options))
    check_source("\n".join(text for row in choices for text in row))
    return Repair(tuple(choices), slots, transfer._encode(tree))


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
            return {"status": "rejected", "error": exc.detail, "preview": None, "legs": []}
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
