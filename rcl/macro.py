"""Explicit invocation of an allowlisted transfer pattern on a fresh observation."""

import math
import re
from dataclasses import dataclass, field
from itertools import permutations

from . import projection, references, routine, script, selection, transfer
from .conformance import check_tree
from .language import NAME, RCLError, check_source

CALL = re.compile(r"([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*)\.apply\(([^()\r\n]*)\)")
SLOT = re.compile(r"[a-z][a-z0-9_]{0,31}")
RELATION = re.compile(r"on\(([xyz])\)|start_([xyz])")


@dataclass(frozen=True)
class Pattern:
    order: str
    targets: tuple
    objects: tuple
    slots: tuple

    def signature(self, tool, name):
        return f"{tool}.apply("+",".join((name, *self.objects, *self.slots))+")"


def pattern(spec):
    """Each target names an explicit parameter or a measured relation to a selected load."""
    if not isinstance(spec, dict) or set(spec) != {"order", "targets"}:
        raise RCLError("INPUT", "Expected an order and its targets")
    order, targets = spec["order"], spec["targets"]
    if (not isinstance(order, str) or not 1 <= len(order) <= transfer.MAX_PAIRS
            or routine.order(order) != order or not isinstance(targets, list) or len(targets) != len(order)):
        raise RCLError("INPUT", "Expected one target per ordered load")
    names = tuple(dict.fromkeys(order))
    slots = []
    for name, target in zip(order, targets):
        if not isinstance(target, str):
            raise RCLError("INPUT", "Expected a target slot")
        rel = RELATION.fullmatch(target)
        if rel:
            if (rel[1] or rel[2]) not in names:
                raise RCLError("INPUT", "Reference to an unknown load variable")
            if rel[1] == name:
                raise RCLError("SELF_REFERENCE", "A load cannot be placed on itself")
        else:
            if not SLOT.fullmatch(target) or target.startswith("start_") or target in set(routine.SYMBOLS):
                raise RCLError("INPUT", "Invalid free target slot")
            if target not in slots:
                slots.append(target)
    return Pattern(order, tuple(targets), names, tuple(slots))


def _start(points, load, radius):
    """Bind by unique measured coincidence. Reject ambiguous objects and ambiguous targets."""
    xyz = points[load]["position_m"]
    targets = [k for k, p in points.items() if p["role"] == "target" and
               "anchor" not in p and math.dist(xyz, p["position_m"]) <= radius]
    target = references.unique(f"start({load})", targets)
    there = [k for k, p in points.items() if p["role"] == "object" and
             math.dist(points[target]["position_m"], p["position_m"]) <= radius]
    references.unique(target, there)
    return target


def bind(source, tree, *, library, tags=False):
    """Expand a single application into ordinary transfers. A final wait must be explicit."""
    check_source(source)
    check_tree(tree)
    first, *tail = [line.strip() for line in source.strip().split("\n")]
    if not tail and (first == script.REST or script.WAIT.fullmatch(first)):
        return first
    match = CALL.fullmatch(first)
    if not match or len(tail) > 1 or (tail and not (tail[0] == script.REST or script.WAIT.fullmatch(tail[0]))):
        raise RCLError("SYNTAX", "Expected one apply call and an optional final wait")
    name, *args = [s.strip() for s in match[2].split(",")]
    if not NAME.fullmatch(name) or not isinstance(library, dict) or name not in library:
        raise RCLError("UNSUPPORTED", "Pattern was not offered", target=name)
    plan = pattern(library[name])
    if len(args) != len(plan.objects)+len(plan.slots):
        raise RCLError("ARITY", "Expected "+plan.signature(match[1], name))
    node = next((n for n in tree["nodes"] if n["path"] == match[1]), None)
    if not node or "handling" not in node or "scene" not in tree:
        raise RCLError("UNSUPPORTED", "Pattern requires a calibrated tool and measured scene")
    points = tree["scene"]["objects"]
    objects = {var: references.resolve(token, "object", points, tags) for var, token in zip(plan.objects, args)}
    if len(set(objects.values())) != len(objects):
        raise RCLError("CONFLICT", "Each variable must name a distinct load")
    targets = {var: references.resolve(token, "target", points, tags)
               for var, token in zip(plan.slots, args[len(objects):])}
    if len(set(targets.values())) != len(targets):
        raise RCLError("CONFLICT", "Different free slots require distinct targets")
    lines = []
    for var, name in zip(plan.order, plan.targets):
        rel = RELATION.fullmatch(name)
        if not rel:
            target = targets[name]
        elif rel[1]:
            target = references.resolve("on("+objects[rel[1]]+")", "target", points, False)
        else:
            target = _start(points, objects[rel[2]], node["handling"]["capture_m"])
        lines.append(f"{match[1]}.transfer({objects[var]},{target})")
    return "\n".join(lines+tail)


def destination_changes(previous, replacement, tree, *, library, tags=False):
    """Compare two applications on one tree. Never infer a missing argument or authorize execution."""
    if type(tags) is not bool:
        raise RCLError("INPUT", "Expected a boolean tag flag")

    def application(source):
        check_source(source)
        match = CALL.fullmatch(source.strip())
        if not match:
            raise RCLError("SYNTAX", "Compare single apply calls without waits")
        program = bind(source, tree, library=library, tags=tags)
        pairs = [transfer.CALL.fullmatch(line)[2].split(",") for line in program.split("\n")]
        return (match[1], match[2].split(",")[0].strip()), pairs

    original, before = application(previous)
    proposed, after = application(replacement)
    if original != proposed or [p[0] for p in before] != [p[0] for p in after]:
        raise RCLError("SCOPE", "A destination edit must preserve the tool, pattern and ordered loads")
    return [dict(step=i, load=load, before=a, after=b)
            for i, ((load, a), (_, b)) in enumerate(zip(before, after)) if a != b]


def _meaning(line, tree, library):
    """Only the point arguments of a single offered application have alternate spellings."""
    if line == script.REST:
        return ("", "", line)
    match = CALL.fullmatch(line)
    if not match or any(c.isspace() for c in line):
        raise RCLError("SYNTAX", "Expected one apply call with literal IDs or unique tags")
    name = match[2].split(",", 1)[0]
    return match[1], name, bind(line, tree, library=library, tags=True)


def _context(tree, library):
    try:
        return transfer._encode((tree, library))
    except (TypeError, ValueError) as exc:
        raise RCLError("INPUT", "Expected a serializable observation and pattern library") from exc


@dataclass(frozen=True)
class AliasMenu:
    """Match an alternate spelling to a unique, already offered plan. This never dispatches it."""

    slots: int
    calls: tuple
    aliases_for: tuple
    meanings: tuple = field(repr=False)
    context: str = field(repr=False)

    def bind(self, answer, tree, *, slots, library):
        check_source(answer)
        if type(slots) is not int or slots != self.slots or self.context != _context(tree, library):
            raise RCLError("STALE", "Use the original observation, pattern library and budget")
        line = answer.strip()
        meaning = _meaning(line, tree, library)
        if meaning not in self.meanings:
            raise RCLError("NO_CHOICE", "No offered application has that pattern and ordered transfers")
        index = self.meanings.index(meaning)
        if line != self.calls[index] and self.calls[index] not in self.aliases_for:
            raise RCLError("NO_CHOICE", "This row requires the exact offered spelling")
        return index+1, self.calls[index]


def alias_menu(tree, calls, *, slots, library, aliases_for=None):
    """Accept alternate IDs only on the specified rows. Exact offered calls keep their indices."""
    check_tree(tree)
    if (type(slots) is not int or slots < 1 or not isinstance(library, dict)
            or not isinstance(calls, (tuple, list)) or not 1 <= len(calls) <= selection.MAX_CHOICES
            or not all(isinstance(line, str) for line in calls)):
        raise RCLError("INPUT", "Expected a bounded program menu, budget and pattern library")
    check_source("\n".join(calls))
    meanings = tuple(_meaning(line, tree, library) for line in calls)
    if len(set(meanings)) != len(meanings):
        raise RCLError("AMBIGUOUS", "Offer one spelling per resolved application")
    if aliases_for is None:
        aliases_for = calls
    if (not isinstance(aliases_for, (tuple, list)) or len(aliases_for) > len(calls)
            or not all(type(row) is str and row in calls for row in aliases_for)
            or len(set(aliases_for)) != len(aliases_for)):
        raise RCLError("INPUT", "List each alias-enabled row once using its offered spelling")
    return AliasMenu(slots, tuple(calls), tuple(aliases_for), meanings, _context(tree, library))


def dispatch(source, tree, slots, request, *, library, tags=False):
    try:
        bound = bind(source, tree, library=library, tags=tags)
    except RCLError as exc:
        return dict(status="rejected", error=exc.detail, preview=None, legs=[])
    result = yield from projection.dispatch(bound, tree, slots, request)
    result["bound"] = bound
    return result


@dataclass(frozen=True)
class ProgramMenu(selection.Menu):
    """Snapshot-local choices. Each row explicitly includes its final wait."""

    definitions: str
    expansions: tuple

    def rows(self):
        return [dict(row, bound=bound) for row, bound in zip(super().rows(), self.expansions)]

    def dispatch(self, answer, tree, slots, request, *, library, literal=False):
        try:
            index, source = self.bind(answer, tree, slots=slots, literal=literal)
            if self != menu(tree, self.tool, slots=slots, library=library, reverse=self.reversed_order):
                raise RCLError("STALE", "Program choices or library changed")
        except RCLError as exc:
            return dict(status="rejected", error=exc.detail, preview=None, legs=[])
        result = yield from dispatch(source, tree, slots, request, library=library)
        result.update(selected=index, program=source)
        return result


def menu(tree, tool, *, slots, library, reverse=False):
    """Offer programs over distinct loads and vacant static pads, without task or reward inputs."""
    check_tree(tree)
    if type(slots) is not int or slots < 1:
        raise RCLError("BUDGET", "A program menu needs at least one slot")
    if type(tool) is not str or not all(NAME.fullmatch(p) for p in tool.split(".")):
        raise RCLError("SYNTAX", "Expected a handling tool path")
    if type(reverse) is not bool or not isinstance(library, dict) or not all(
            isinstance(k, str) and NAME.fullmatch(k) for k in library):
        raise RCLError("INPUT", "Expected named patterns and a boolean order flag")
    if len(library) > selection.MAX_CHOICES:
        raise RCLError("BUDGET", "Too many programs")
    _, node, _ = transfer._device(tree, tool, ())
    radius = node["handling"]["capture_m"]
    points = tree["scene"]["objects"]
    loads = sorted(k for k, v in points.items() if v["role"] == "object")
    pads = sorted(k for k, v in points.items() if v["role"] == "target" and "anchor" not in v and
                  all(math.dist(points[x]["position_m"], v["position_m"]) > radius for x in loads))
    entries = []
    budget = 4*selection.MAX_CHOICES
    for name in sorted(library):
        plan = pattern(library[name])
        m, n = len(plan.objects), len(plan.slots)
        if 2*len(plan.order)+1 > slots or m > len(loads) or n > len(pads):
            continue
        budget -= math.perm(len(loads), m)*math.perm(len(pads), n)
        if budget < 0:
            raise RCLError("BUDGET", "Too many program bindings to inspect")
        for objects in permutations(loads, m):
            for targets in permutations(pads, n):
                args = ",".join((name, *objects, *targets))
                source = f"{tool}.apply({args})\n"+script.REST
                try:
                    bound = bind(source, tree, library=library)
                    effect = projection.project(bound, tree, slots=slots)
                except RCLError:
                    continue
                if effect["projected_m"] is not None:
                    entries.append((source, bound))
    try:
        script.prepare(script.REST, tree, slots=slots)
    except RCLError:
        pass
    else:
        entries.append((script.REST, script.REST))
    if len(entries) > selection.MAX_CHOICES:
        raise RCLError("BUDGET", "Too many choices for a single menu")
    if reverse:
        entries.reverse()
    return ProgramMenu(tree["snapshot"], tool, slots, reverse, tuple(s for s, _ in entries),
                       transfer._encode(tree), transfer._encode(library), tuple(b for _, b in entries))
