"""Optional client-side grouping of single compact calls. No new robot syntax or authorization."""

import json
import re
from collections import Counter
from itertools import zip_longest

from .compact import catalog, expand
from .language import (
    MAX_BYTES,
    MAX_ITEMS,
    MAX_MS,
    MAX_WIDTH,
    NAME,
    RCLError,
    check_source,
    compile_rcl,
)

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


def clock(program):
    """Project checked IR to nominal milliseconds per target, preserving separate waits."""
    rows = []
    for i, step in enumerate(program["steps"]):
        if "wait_ms" in step:
            rows.append({"wait_ms": step["wait_ms"]})
            continue
        times = {a["target"]: a["ms"] for a in step["do"]}
        if len(times) != len(step["do"]):
            raise RCLError("CONFLICT", "A target occurs twice in one clock group", step=i)
        rows.append({"do_ms": times})
    return rows


def _target_size(name, chars, step):
    if type(name) is not str or len(name)+chars > MAX_BYTES or not all(
        NAME.fullmatch(part) for part in name.split(".")
    ):
        raise RCLError("INPUT", "Invalid clock target", step=step)
    return chars + len(name)


def _validate_clock(rows):
    if type(rows) is not list or not rows:
        raise RCLError("INPUT", "Expected a non-empty list of clock groups")
    items = elapsed = chars = 0
    for i, group in enumerate(rows):
        if type(group) is not dict or len(group) != 1:
            raise RCLError("INPUT", "Expected a wait_ms or do_ms group", step=i)
        if "wait_ms" in group:
            values = [group["wait_ms"]]
        else:
            times = group.get("do_ms")
            if type(times) is not dict or not 1 <= len(times) <= MAX_WIDTH:
                raise RCLError("INPUT", "Expected do_ms with 1..4 targets", step=i)
            for name in times:
                chars = _target_size(name, chars, i)
            values = times.values()
        if any(type(ms) is not int or not 1 <= ms <= MAX_MS for ms in values):
            raise RCLError("INPUT", "Expected integer milliseconds in 1..10000", step=i)
        items += len(values)
        elapsed += max(values)
        if items > MAX_ITEMS or elapsed > MAX_MS:
            raise RCLError("BUDGET", "Clock exceeds the batch limit", step=i)


def read_clock(source):
    """Decode a bounded JSON clock. Repeated targets or fields must not overwrite a value."""
    check_source(source)

    def distinct(pairs):
        row = dict(pairs)
        if len(row) != len(pairs):
            raise ValueError("Duplicate clock key")
        return row

    try:
        rows = json.loads(source, object_pairs_hook=distinct)
    except (ValueError, RecursionError) as exc:
        raise RCLError("INPUT", "Expected JSON clock groups with unique keys") from exc
    _validate_clock(rows)
    return rows


def check_durations(rows, supplied_ms):
    """Account for each independently supplied duration once, including waits.

    This tests values and multiplicity. To verify their targets and order use
    check_clock with a separate schedule as well.
    """
    _validate_clock(rows)
    if (type(supplied_ms) not in (list, tuple) or len(supplied_ms) > MAX_ITEMS
            or any(type(ms) is not int or not 1 <= ms <= MAX_MS for ms in supplied_ms)):
        raise RCLError("INPUT", "Supply one integer duration per timed operation")
    remaining = Counter(supplied_ms)
    for i, group in enumerate(rows):
        values = group["do_ms"].values() if "do_ms" in group else [group["wait_ms"]]
        for ms in values:
            if remaining[ms] == 0:
                raise RCLError("TIMING", "Unspecified or reused duration", step=i, actual=ms)
            remaining[ms] -= 1
    if any(remaining.values()):
        raise RCLError("TIMING", "Unused durations", expected=sorted(remaining.elements()))


def check_groups(rows, groups):
    """Compare clock rows to independently supplied groups of parts in order.

    An empty group is an explicit wait. The order of simultaneous parts and
    their individual times are outside this comparison.
    """
    _validate_clock(rows)
    if type(groups) not in (list, tuple) or not 1 <= len(groups) <= MAX_ITEMS:
        raise RCLError("INPUT", "Expected a non-empty sequence of part groups")
    expected = []
    items = chars = 0
    for i, parts in enumerate(groups):
        if type(parts) not in (list, tuple) or len(parts) > MAX_WIDTH:
            raise RCLError("INPUT", "Expected a group of up to four parts or an empty wait", step=i)
        items += max(1, len(parts))
        if items > MAX_ITEMS:
            raise RCLError("BUDGET", "Part groups exceed the batch limit", step=i)
        for name in parts:
            chars = _target_size(name, chars, i)
        if len(set(parts)) != len(parts):
            raise RCLError("INPUT", "A part occurs twice in one group", step=i)
        expected.append(sorted(parts))
    actual = (sorted(row.get("do_ms", {})) for row in rows)
    for i, (wanted, found) in enumerate(zip_longest(expected, actual)):
        if wanted != found:
            raise RCLError("TIMING", "Part grouping differs from the request",
                           step=i, expected=wanted, actual=found)


def read_rows(source, *, supplied_ms=None):
    """Parse a non-executable schedule. One line per group, plus for simultaneous parts."""
    check_source(source)
    lines = source.replace("\r\n", "\n").strip(" \t\n")
    if lines == "?":
        raise RCLError("TIMING", "Incomplete schedule")
    rows = []
    for i, raw in enumerate(lines.split("\n")):
        line = raw.strip(" \t")
        wait = WAIT.fullmatch(line)
        if wait:
            rows.append({"wait_ms": int(wait[1])})
        else:
            times = {}
            for part in line.split("+"):
                match = re.fullmatch(r"([a-z][a-z0-9_.]*)=([1-9][0-9]{0,4})ms", part.strip(" \t"))
                if not match or match[1] in times:
                    raise RCLError("SYNTAX", "Expected a unique target=durationms in this group", step=i)
                times[match[1]] = int(match[2])
            rows.append({"do_ms": times})
    if supplied_ms is not None:
        check_durations(rows, supplied_ms)
    else:
        _validate_clock(rows)
    return rows


def check_clock(expected, program):
    """Compare an independent clock with checked IR. Only target times and waits are checked."""
    _validate_clock(expected)
    for i, (wanted, actual) in enumerate(zip_longest(expected, clock(program))):
        if wanted != actual:
            raise RCLError("TIMING", "Action durations or wait differ from the expected clock",
                           step=i, expected=wanted, actual=actual)


def _rows(calls, count):
    check_source(calls)
    lines = calls.replace("\r\n", "\n").strip(" \t\n")
    rows = [] if not lines else [line.strip(" \t") for line in lines.split("\n")]
    if len(rows) != count:
        raise RCLError("ARITY", "Expected one row per action, excluding pauses")
    for i, row in enumerate(rows):
        if not row or "//" in row or "\r" in row:
            raise RCLError("SYNTAX", f"Expected a single uncommented call on row {i+1}")
    return rows


def bind_clock(expected, calls, tree, *, window_ms=None):
    """Assemble untimed action rows under a separate clock. Never retime a supplied program."""
    _validate_clock(expected)
    if window_ms is not None and (type(window_ms) is not int or not 1 <= window_ms <= MAX_MS):
        raise RCLError("TIME_GRID", "Expected an integer window within one batch")
    count = sum(len(group.get("do_ms", {})) for group in expected)
    rows = iter(_rows(calls, count))
    menu = catalog(tree)["calls"]
    shape, timed = [], []
    for i, group in enumerate(expected):
        times = group.get("do_ms")
        values = times.values() if times else [group["wait_ms"]]
        if window_ms and any(ms % window_ms for ms in values):
            raise RCLError("TIME_GRID", "Expected whole control windows", step=i)
        if not times:
            shape.append(f"wait_ms({group['wait_ms']})")
            continue
        shape.append(str(len(times)))
        remaining = set(times)
        for _ in times:
            leaf = re.fullmatch(r"([a-z0-9_.]+)[ \t]*\(([^()]*)\)", next(rows))
            if not leaf or leaf[1] not in menu:
                raise RCLError("SYNTAX", "Expected one enabled compact action per row", step=i)
            key, args = leaf[1], leaf[2].strip(" \t")
            spec = menu[key]
            if "timing" in spec:
                raise RCLError("TIMING", "This action has its own timing contract", step=i)
            if (len(args.split(",")) if args else 0) != len(spec["args"]):
                raise RCLError("ARITY", "Supply the catalog arguments without a duration", step=i)
            target = key.rsplit(".", 1)[0]
            if target not in remaining:
                raise RCLError("TIMING", "Unexpected or repeated target in clock group", step=i, target=target)
            remaining.remove(target)
            timed.append(f"{key}({args}{',' if args else ''}{times[target]}ms)")
    result = bind(" ".join(shape), "\n".join(timed), tree)
    check_clock(expected, compile_rcl(expand(result, tree)))
    return result


def bind(source, calls, tree):
    """Fill groups left to right, with one leaf call per line. Return ordinary compact source."""
    groups = parse(source)
    rows = _rows(calls, sum(n for n in groups if isinstance(n, int)))
    for i, row in enumerate(rows):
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
