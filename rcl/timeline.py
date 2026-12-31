"""Optional client-side grouping of single compact calls. No new robot syntax or authorization."""

import re
from itertools import zip_longest

from .compact import expand
from .language import MAX_ITEMS, MAX_MS, MAX_WIDTH, RCLError, check_source, compile_rcl

WAIT = re.compile(r"wait_ms\(([1-9][0-9]{0,5})\)")


def parse(source):
    """Read one line of group widths and explicit pauses. Waits occupy no action rows."""
    check_source(source)
    tokens = re.split(r"[ \t]+", source.strip(" \t"))
    groups = []
    items = paused = 0
    for i, token in enumerate(tokens):
        wait = WAIT.fullmatch(token)
        if wait:
            paused += int(wait[1])
            items += 1
            groups.append(token)
        elif re.fullmatch(r"[1-9]", token) and int(token) <= MAX_WIDTH:
            items += int(token)
            groups.append(int(token))
        else:
            raise RCLError("SYNTAX", "Expected a group width 1..4 or wait_ms(n)", step=i)
        if items > MAX_ITEMS or paused > MAX_MS:
            raise RCLError("BUDGET", "Timing alone exceeds the batch limit", step=i)
    return tuple(groups)


def _groups(program):
    for group in program["steps"]:
        if "wait_ms" in group:
            yield f"wait_ms({group['wait_ms']})"
        else:
            yield len(group["do"])


def pattern(program):
    """Describe a checked IR program. Durations of movements are not part of this projection."""
    return " ".join(map(str, _groups(program)))


def check(source, program):
    """Require the exact order, widths and wait durations on an already checked program."""
    for i, (expected, actual) in enumerate(zip_longest(parse(source), _groups(program))):
        if actual != expected:
            raise RCLError("TIMING", f"Expected {expected or 'end'}, got {actual or 'end'}", step=i)


def bind(source, calls, tree):
    """Fill groups left to right, with one leaf call per line. Return ordinary compact source."""
    groups = parse(source)
    check_source(calls)
    lines = calls.replace("\r\n", "\n").strip(" \t\n")
    rows = [] if not lines else [line.strip(" \t") for line in lines.split("\n")]
    if len(rows) != sum(n for n in groups if isinstance(n, int)):
        raise RCLError("ARITY", "Expected one row per action, excluding pauses")
    for i, row in enumerate(rows):
        if not row or "//" in row or "\r" in row:
            raise RCLError("SYNTAX", f"Expected a single uncommented call on row {i+1}")
        # Validate rows in isolation first. A comma or chained call must never
        # change where a later action lands in the assembled program.
        steps = compile_rcl(expand(row, tree))["steps"]
        if len(steps) != 1 or len(steps[0].get("do", [])) != 1:
            raise RCLError("ARITY", f"Expected exactly one action on row {i+1}")
    output = []
    start = 0
    for group in groups:
        if isinstance(group, str):
            output.append(group)
        else:
            parts = rows[start:start+group]
            output.append(parts[0] if group == 1 else "parallel("+",".join(parts)+")")
            start += group
    result = "\n".join(output)
    check(source, compile_rcl(expand(result, tree)))
    return result
