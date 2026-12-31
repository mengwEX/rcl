"""Optional line-oriented handling plans. No inferred arguments, implicit waits or automatic repairs."""

import re
from dataclasses import dataclass

from . import transfer
from .compact import expand
from .conformance import check_tree
from .language import MAX_MS, RCLError, check_source

STAGE = re.compile(r"([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*)\.(pick|place)\(([^()\n]*)\)")
WAIT = re.compile(r"wait_ms\(([0-9]{1,6})\)")
REST = "wait_remaining()"
MAX_SLOTS = 3*transfer.MAX_PAIRS


def _parse(source, tree):
    lines = [line.strip() for line in source.strip().split("\n")]
    pairs, tool, loaded = [], None, None
    for i, line in enumerate(lines, 1):
        wait = WAIT.fullmatch(line)
        if wait or line == REST:
            if loaded or not pairs or pairs[-1][2] is not None:
                raise RCLError("BATCH", "Use a single wait only after a complete transfer", line=i)
            if line == REST and i != len(lines):
                raise RCLError("BATCH", "Only a final wait can use the remaining clock", line=i)
            pairs[-1][2] = int(wait[1]) if wait else REST
            continue
        stage, move = STAGE.fullmatch(line), transfer.CALL.fullmatch(line)
        if not (stage or move):
            raise RCLError("SYNTAX", "Write one handling call or wait per line", line=i)
        current = (stage or move)[1]
        if tool is not None and tool != current:
            raise RCLError("CONFLICT", "One script uses a single handling tool", line=i)
        tool = current
        if move:
            ids = transfer._ids(move[2], tree)
            if loaded or len(ids) % 2:
                raise RCLError("ARITY", "Expected complete transfer pairs", line=i)
            pairs.extend([a, b, None] for a, b in zip(ids[::2], ids[1::2]))
        else:
            ids = transfer._ids(stage[3], tree)
            if stage[2] == "pick":
                if loaded or len(ids) != 1:
                    raise RCLError("BATCH", "Each pick needs one object and a subsequent place", line=i)
                loaded = ids[0]
            else:
                if not loaded or len(ids) not in (1, 2):
                    raise RCLError("BATCH", "Follow a pick with place(target) or place(object,target)", line=i)
                if len(ids) == 2 and ids[0] != loaded:
                    raise RCLError("LOAD", "Place names a different load than the preceding pick", line=i)
                pairs.append([loaded, ids[-1], None])
                loaded = None
        if len(pairs) > transfer.MAX_PAIRS:
            raise RCLError("BUDGET", "Too many handling pairs", line=i)
    if loaded or not pairs:
        raise RCLError("BATCH", "Expected a complete handling script")
    return tool, pairs


@dataclass(frozen=True)
class Script:
    """The static plan records every dispatch, including each wait. It grants no device permission."""

    tool: str
    parts: tuple
    legs: tuple
    durations: tuple
    device: str

    def preview(self):
        return dict(status="valid", planned_ms=sum(self.durations), legs=list(self.legs),
                    durations_ms=list(self.durations))


def prepare(source, tree, *, slots=MAX_SLOTS):
    check_source(source)
    check_tree(tree)
    if "scene" not in tree:
        raise RCLError("UNSUPPORTED", "Handling scripts need a measured scene")
    if type(slots) is not int or slots < 1:
        raise RCLError("BUDGET", "No dispatch slots")
    remaining = tree["scene"]["remaining_ms"]
    if remaining is None or remaining <= 0:
        raise RCLError("BUDGET", "A finite positive clock is required")
    if source.strip() == REST:
        if remaining > MAX_MS:
            raise RCLError("BUDGET", "Remaining time does not fit one bounded wait")
        wait = f"wait_ms({remaining})"
        expand(wait, tree)
        return Script("", (wait,), (wait,), (remaining,), "")
    tool, pairs = _parse(source, tree)
    names = ",".join(name for item, target, _ in pairs for name in (item, target))
    main = transfer.prepare(f"{tool}.transfer({names})", tree, slots=slots)
    calls = main.preview()["legs"]
    parts, legs, times = [], [], []
    for i, (item, target, delay) in enumerate(pairs):
        parts.append(f"{tool}.transfer({item},{target})")
        legs.extend(calls[2*i:2*i+2])
        times.extend(main.durations[2*i:2*i+2])
        if delay is not None:
            duration = remaining-sum(times) if delay == REST else delay
            if not 0 < duration <= MAX_MS:
                raise RCLError("BUDGET", "Every wait must fit one bounded batch")
            wait = f"wait_ms({duration})"
            expand(wait, tree)
            parts.append(wait)
            legs.append(wait)
            times.append(duration)
    if len(legs) > slots or sum(times) > remaining:
        raise RCLError("BUDGET", "Script exceeds the remaining dispatch slots or clock")
    return Script(tool, tuple(parts), tuple(legs), tuple(times), main.device)


def _validate_leg(before, leg, plan, index, seen):
    after, r = leg["after"], leg["receipt"]
    a, b = before["scene"], after["scene"]
    ms = plan.durations[index]
    check_tree(after)
    if (after["snapshot"] in seen or before["snapshot"] != r["before"] or r["after"] != after["snapshot"] or
            r["elapsed_ms"] != ms or b["remaining_ms"] != a["remaining_ms"]-ms or
            a["tick_ms"] != b["tick_ms"] or (b["tick"]-a["tick"])*a["tick_ms"] != ms or
            leg["source"] != plan.legs[index] or
            (leg["source"].startswith("wait_ms(") and r["reports"] != [])):
        raise RCLError("STALE", "Script clock or receipt changed", step=index)
    if plan.tool and transfer._device(after, plan.tool, ())[0] != plan.device:
        raise RCLError("STALE", "Handling device changed", step=index)
    seen.add(after["snapshot"])
    return after


def dispatch(source, tree, slots, request):
    """Yield ordinary RCL transport requests. Single compact commands retain their own syntax."""
    legs, preview = [], None
    try:
        check_source(source)
        lines = source.strip()
        if lines != REST and "\n" not in lines:
            return (yield from transfer.dispatch(source, tree, slots, request))
        plan = prepare(source, tree, slots=slots)
        preview = plan.preview()
        seen = {tree["snapshot"]}
        for i, part in enumerate(plan.parts):
            result = yield from transfer.dispatch(part, tree, slots-len(legs), f"{request}-{i}", max_pairs=1,
                                                  prior_snapshots=seen)
            start = len(legs)
            legs.extend(result["legs"])
            if result["status"] != "succeeded":
                status = "failed" if start and result["status"] == "rejected" else result["status"]
                return dict(status=status, error=result.get("error"), preview=preview, legs=legs)
            for index, leg in enumerate(result["legs"], start):
                tree = _validate_leg(tree, leg, plan, index, seen)
        return dict(status="succeeded", preview=preview, legs=legs)
    except RCLError as exc:
        return dict(status="failed" if legs else "rejected", error=exc.detail, preview=preview, legs=legs)
