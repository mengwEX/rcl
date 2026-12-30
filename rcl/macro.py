"""Explicit invocation of an allowlisted transfer pattern on a fresh observation."""

import math
import re
from dataclasses import dataclass

from . import projection, references, routine, script, transfer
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


def dispatch(source, tree, slots, request, *, library, tags=False):
    try:
        bound = bind(source, tree, library=library, tags=tags)
    except RCLError as exc:
        return dict(status="rejected", error=exc.detail, preview=None, legs=[])
    result = yield from projection.dispatch(bound, tree, slots, request)
    result["bound"] = bound
    return result
