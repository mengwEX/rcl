"""Client-side reuse of an explicit, bounded load order. All destinations come from the caller."""

import re

from . import projection, references, script, transfer
from .conformance import check_tree
from .language import RCLError, check_source

CALL = re.compile(r"([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*)\.routine\(([^\r\n]*)\)")
SYMBOLS = "xyz"


def order(items):
    """Name loads by order of first use. Store no device ID, object ID, pose, duration or task."""
    if not 1 <= len(items) <= transfer.MAX_PAIRS:
        raise RCLError("BUDGET", "Expected one to three loads")
    letters = dict(zip(dict.fromkeys(items), SYMBOLS))
    return "".join(letters[name] for name in items)


def extract(source, tree):
    """Describe the order in a checked script. A caller must verify outcomes before reuse."""
    plan = script.prepare(source, tree)
    items, destinations = [], []
    for i, line in enumerate(plan.parts):
        pair = transfer.CALL.fullmatch(line)
        if pair:
            item, target = pair[2].split(",")
            items.append(item)
            destinations.append(target)
        elif i != len(plan.parts)-1 or not items:
            raise RCLError("BATCH", "An order cannot record intermediate waits")
    return dict(order=order(items), objects=list(dict.fromkeys(items)), targets=destinations)


def _expand(match, points, allowed):
    args = [s.strip() for s in match[2].split(",")]
    key = args[0]
    if not key or len(key) > transfer.MAX_PAIRS or order(key) != key:
        raise RCLError("SYNTAX", "Use x, y and z in order of first use")
    if not isinstance(allowed, (set, frozenset, tuple, list)) or key not in allowed:
        raise RCLError("UNSUPPORTED", "This order was not offered", target=key)
    names = list(dict.fromkeys(key))
    start = 1+len(names)
    if len(args) != start+len(key):
        raise RCLError("ARITY", "Supply each distinct load, then one target per move")
    objects = [references.resolve(token, "object", points, False) for token in args[1:start]]
    if len(set(objects)) != len(names):
        raise RCLError("CONFLICT", "Each variable must name a different object")
    targets = [references.resolve(token, "target", points, False) for token in args[start:]]
    loads = dict(zip(names, objects))
    return [f"{match[1]}.transfer({loads[symbol]},{target})" for symbol, target in zip(key, targets)]


def bind(source, tree, *, allowed):
    """Compile exactly one routine and an optional explicit wait, or an explicit wait alone."""
    check_source(source)
    check_tree(tree)
    first, *tail = [line.strip() for line in source.strip().split("\n")]
    if not tail and (first == script.REST or script.WAIT.fullmatch(first)):
        return first
    match = CALL.fullmatch(first)
    if not match or len(tail) > 1 or (tail and not (tail[0] == script.REST or script.WAIT.fullmatch(tail[0]))):
        raise RCLError("SYNTAX", "Expected a routine optionally followed by one wait")
    if "scene" not in tree:
        raise RCLError("UNSUPPORTED", "No measured scene")
    moves = _expand(match, tree["scene"]["objects"], allowed)
    return "\n".join(moves+tail)


def dispatch(source, tree, slots, request, *, allowed):
    """Same projected conflicts, per-leg measurements, time limits and receipts as expanded moves."""
    try:
        bound = bind(source, tree, allowed=allowed)
    except RCLError as exc:
        return dict(status="rejected", error=exc.detail, preview=None, legs=[])
    result = yield from projection.dispatch(bound, tree, slots, request)
    result["bound"] = bound
    return result
