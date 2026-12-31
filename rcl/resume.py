"""Continue a checked program after one measured transfer and a new operator decision."""

import re
from collections import Counter
from dataclasses import dataclass

from . import expect, macro, projection, script, selection, shortcuts, transfer
from .compact import COMPACT
from .language import RCLError, check_source
from .projection import _placement
from .session import Session

_NAMED = re.compile(r"([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*)\.resume\("
                    r"[a-z][a-z0-9_]*(?:,@?[a-z][a-z0-9_]*)*\)")


def stable_calls(calls):
    """A presentation order for named continuations of one verified release. No execution authority."""
    if not isinstance(calls, (tuple, list)):
        raise RCLError("INPUT", "Expected a list of named continuation calls")
    if len(calls) > selection.MAX_CHOICES:
        raise RCLError("BUDGET", "Too many continuations")
    tool = None
    for call in calls:
        check_source(call)
        if call == script.REST:
            continue
        match = _NAMED.fullmatch(call)
        if not match:
            raise RCLError("SYNTAX", "Only named resume calls and an explicit remaining wait can be reordered")
        if tool is not None and match[1] != tool:
            raise RCLError("INPUT", "Continuations must refer to one tool")
        tool = match[1]
    if len(set(calls)) != len(calls):
        raise RCLError("AMBIGUOUS", "A named continuation must appear exactly once")
    return tuple(sorted(calls, key=lambda call: (call == script.REST, call)))


@dataclass(frozen=True)
class Option:
    call: str
    program: str
    bound: str


def starts(menu):
    """Distinct first moves of an existing offer, with literal object and target IDs."""
    return tuple(dict.fromkeys(s.split("\n", 1)[0] for s in menu.expansions if s != script.REST))


def _prefix(tree, slots, start, menu, library, result, previous):
    if not isinstance(menu, shortcuts.Choices) or menu != shortcuts.offer(
            start, menu.tool, menu.programs, slots=menu.slots, library=library, tags=menu.tags):
        raise RCLError("STALE", "Use the original program menu and initial observation")
    if type(slots) is not int or not 1 <= slots <= menu.slots-2:
        raise RCLError("BUDGET", "Deduct at least the two completed dispatches")
    if (not isinstance(result, dict) or result.get("status") != "succeeded" or
            result.get("bound") not in starts(menu) or not isinstance(result.get("legs"), list)
            or len(result["legs"]) != 2 or not isinstance(previous, str) or not previous):
        raise RCLError("TRANSFER_STOP", "Expected one successful opening transfer")
    plan = transfer.prepare(result["bound"], start, max_pairs=1)
    if plan.preview() != result.get("preview"):
        raise RCLError("STALE", "Opening plan changed")
    before, local = start, Session()
    for i, leg in enumerate(result["legs"], 1):
        if (not isinstance(leg, dict) or not isinstance(leg.get("receipt"), dict)
                or not isinstance(leg.get("after"), dict) or leg.get("source") != plan.next_call(before)
                or leg["receipt"].get("request_id") != f"{previous}-{i}"):
            raise RCLError("STALE", "Missing or mismatched opening receipt")
        local._bind(before)
        expected = local.check(before["snapshot"], leg["source"], syntax=COMPACT, preview=True)
        if leg.get("check") != expected or expected["status"] != "valid":
            raise RCLError("STALE", "Opening preflight changed")
        plan = plan.advance(before, leg["receipt"], leg["after"])
        before = leg["after"]
    if transfer._encode(before) != transfer._encode(tree) or plan.next_call(tree) is not None:
        raise RCLError("STALE", "Continue only at the observed release")
    initial = start["scene"]["objects"]
    current = tree["scene"]["objects"]
    if initial.keys() != current.keys() or any(
            p["role"] != current[k]["role"] or
            (p["role"] == "target" and "anchor" not in p and current[k]["position_m"] != p["position_m"])
            for k, p in initial.items()):
        raise RCLError("STALE", "Landmarks changed since binding")


_UNRESTRICTED = object()


def _loads(option, tree, slots):
    if option.bound == script.REST:
        return ()
    return tuple(item for item, _ in transfer.prepare(option.bound, tree, slots=slots).pairs)


def offer(tree, slots, *, start, menu, library, result, previous, pickups=_UNRESTRICTED):
    """Keep original bindings. Recheck each suffix using the current pose, budget and obstructions."""
    try:
        _prefix(tree, slots, start, menu, library, result, previous)
    except RCLError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        raise RCLError("INPUT", "Malformed starting context or receipt") from exc
    candidates = []
    for program, expansion in zip(menu.programs, menu.expansions):
        first, *tail = expansion.splitlines()
        if not tail or first != result["bound"]:
            continue
        args = macro.CALL.fullmatch(program)[2]
        parts = ",".join(transfer.CALL.fullmatch(line)[2] for line in tail)
        candidates.append((args.split(",")[0], args, program, f"{menu.tool}.transfer({parts})"))
    counts = Counter(row[0] for row in candidates)
    rows = []
    for name, args, program, bound in candidates:
        # A change in available time or geometry cannot make a previously ambiguous name unique.
        key = name if counts[name] == 1 else args
        try:
            effect = projection.project(bound, tree, slots=slots)
        except RCLError as exc:
            if exc.detail["code"] in ("BUDGET", "OCCUPIED", "BLOCKED"):
                continue
            raise
        if effect["projected_m"] is not None:
            rows.append(Option(f"{menu.tool}.resume({key})", program, bound))
    if script.REST in menu.calls:
        script.prepare(script.REST, tree, slots=slots)
        rows.append(Option(script.REST, script.REST, script.REST))
    if pickups is not _UNRESTRICTED:
        order = expect._pickup_order(pickups, menu.tool, tree["scene"]["objects"], menu.tags)
        rows = [row for row in rows if _loads(row, tree, slots) == order]
    return tuple(rows)


def _suffixes(tree, slots, context):
    options = offer(tree, slots, **context)
    return {o.call: () if o.bound == script.REST else transfer.prepare(o.bound, tree, slots=slots).pairs
            for o in options}


def transfer_counts(tree, slots, **context):
    """Number of requested pick/place pairs per continuation, after the verified release."""
    return {call: len(pairs) for call, pairs in _suffixes(tree, slots, context).items()}


def transfer_effects(tree, slots, **context):
    """Describe planned transfers only. An unselected load could still move through contact."""
    suffixes = _suffixes(tree, slots, context)
    loads = {k for k, p in tree["scene"]["objects"].items() if p["role"] == "object"}
    return {call: dict(moves=[dict(load=obj, to=target) for obj, target in pairs],
                       no_transfer_for=sorted(loads-{obj for obj, _ in pairs}))
            for call, pairs in suffixes.items()}


def placement_references(tree, slots, **context):
    """Describe each remaining placement relative to a live anchor or original centers.

    Above means a positive world Z offset only. These are ordered waypoint descriptions,
    not assertions about support, contact or the outcome of any later move.
    """
    suffixes = _suffixes(tree, slots, context)
    current = tree["scene"]["objects"]
    initial = context["start"]["scene"]["objects"]
    return {call: [_placement(load, key, current[key], initial) for load, key in pairs]
            for call, pairs in suffixes.items()}


def _delivery_labels(points, first, delivered, remaining):
    loads = {key for key, point in points.items() if point["role"] == "object"}
    if len(loads) != 2 or first not in loads:
        raise RCLError("AMBIGUOUS", "A delivery view needs exactly one other load")
    for label in (delivered, remaining):
        if (not isinstance(label, str) or not 1 <= len(label) <= 96 or
                not label.isprintable() or label != label.strip()):
            raise RCLError("INPUT", "Use a short single-line display label")
    if delivered == remaining or delivered in points or remaining in points:
        raise RCLError("AMBIGUOUS", "Use distinct display labels outside the point IDs")
    return {key: delivered if key == first else remaining for key in loads}


def delivery_references(tree, slots, *, delivered="delivered", remaining="remaining", **context):
    """Two-load display at a verified release. Labels never become RCL identifiers."""
    placements = placement_references(tree, slots, **context)
    first = transfer.prepare(context["result"]["bound"], context["start"], max_pairs=1).pairs[0][0]
    labels = _delivery_labels(tree["scene"]["objects"], first, delivered, remaining)
    # The placements are new records. Keep target IDs and physical offsets verbatim.
    for moves in placements.values():
        for move in moves:
            for field in ("load", "above", "anchor"):
                if field in move:
                    move[field] = labels[move[field]]
            if "at_start_of" in move:
                move["at_start_of"] = [labels[key] for key in move["at_start_of"]]
    return placements


def dispatch(answer, tree, slots, request, *, literal=False, **context):
    """One explicit choice. Reject missing, ambiguous or stale options before any further dispatch."""
    try:
        check_source(answer)
        if (type(literal) is not bool or not isinstance(request, str) or not request
                or request == context.get("previous")):
            raise RCLError("INPUT", "Use an explicit spelling mode and a fresh request ID")
        options = offer(tree, slots, **context)
        matches = [opt for opt in options if (opt.bound if literal else opt.call) == answer.strip()]
        if len(matches) != 1:
            raise RCLError("AMBIGUOUS" if matches else "NO_CHOICE", "Expected one offered continuation")
        choice, = matches
        if "pickups" in context:
            order = list(_loads(choice, tree, slots))
    except RCLError as exc:
        return dict(status="rejected", error=exc.detail, preview=None, legs=[])
    if choice.bound == script.REST:
        out = yield from script.dispatch(script.REST, tree, slots, request)
    else:
        prior = (context["start"]["snapshot"], context["result"]["legs"][0]["after"]["snapshot"])
        out = yield from transfer.dispatch(choice.bound, tree, slots, request, prior_snapshots=prior)
    out.update(bound=choice.bound, program=choice.program)
    if "pickups" in context:
        out["pickups"] = order
    return out
