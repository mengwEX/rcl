"""Read-only consistency checks for one completed RCL batch. Never dispatch or retry."""

import json
import math
import re

from .adapter import _report
from .checker import validate
from .compact import COMPACT, expand
from .conformance import check_tree
from .language import RCLError, compile_rcl
from .profiles import PROFILE


def _require(value, message, **where):
    if not value:
        raise RCLError("RECEIPT", message, **where)


def _same(expected, given):
    """Account for arithmetic roundoff across hosts, keeping booleans distinct from numbers."""
    if isinstance(expected, dict):
        return (isinstance(given, dict) and expected.keys() == given.keys() and
                all(_same(v, given[k]) for k, v in expected.items()))
    if isinstance(expected, list):
        return (isinstance(given, list) and len(expected) == len(given) and
                all(_same(a, b) for a, b in zip(expected, given)))
    if type(expected) is float:
        return type(given) in (int, float) and math.isclose(expected, given, rel_tol=1e-10, abs_tol=1e-12)
    return type(expected) is type(given) and expected == given


def _recompute(step, action, cap, scene, report):
    op = action["op"]
    if op == "clamp":
        value = report["gap_samples_m"]
    elif op == "press":
        value = report["active_samples"]
        if "contact_window_ms" in cap:
            value = dict(active_samples=value, contact_samples=report["contact_samples"])
    elif op == "path":
        value = report["measurements"]
        _require(len(value) == len(action["points"]) and
                 all(m["elapsed_ms"] == p["ms"] for m, p in zip(value, action["points"])),
                 "Incomplete path timing", step=step)
    else:
        value = report["actual"]
    expected = _report(step, action, cap, scene, value)
    if op == "path":
        _require(all(m["error_m"] <= cap["max_via_error_m"] for m in expected["measurements"][:-1]),
                 "Missed via point", step=step)
    return expected


def measured(tree, step, action, report):
    """Exact reference-host comparison for plans that already know each target."""
    try:
        nodes = {n["path"]: n for n in tree["nodes"]}
        cap = nodes[action["target"]]["actions"][action["op"]]
        expected = _recompute(step, action, cap, tree["scene"], report)
        return expected["status"] == "succeeded" and _same(expected, report) and expected == report
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return False


def _request(before, source, receipt, after, request_id, syntax):
    check_tree(before)
    check_tree(after)
    _require(isinstance(request_id, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", request_id),
             "Expected a valid original request ID")
    _require(isinstance(receipt, dict), "Expected a receipt")
    json.dumps(receipt, allow_nan=False)
    if (receipt.get("request_id") != request_id or
            any(before[k] != after[k] for k in ("profile", "robot")) or
            receipt.get("before") != before["snapshot"] or receipt.get("after") != after["snapshot"] or
            before["snapshot"] == after["snapshot"] or
            after.get("instruction_revision", 0) < before.get("instruction_revision", 0)):
        raise RCLError("STALE", "Mismatched device, request or observation")
    if syntax == COMPACT:
        source = expand(source, before)
    elif syntax != "rcl":
        raise RCLError("SYNTAX_VERSION", "Choose rcl or " + COMPACT)
    program = compile_rcl(source)
    ms = validate(program, before)
    elapsed = receipt.get("elapsed_ms")
    _require(type(elapsed) is int and 0 <= elapsed <= ms, "Invalid elapsed time")
    scene = before.get("scene")
    if before["profile"] != PROFILE:
        end = after["scene"]
        if (end["tick_ms"] != scene["tick_ms"] or (end["tick"]-scene["tick"])*scene["tick_ms"] != elapsed):
            raise RCLError("STALE", "Measured clock disagrees with the receipt")
    return program["steps"], ms


def _reports(before, receipt, groups, partial=None):
    scene = before.get("scene")
    actions = [(i, a) for i, g in enumerate(groups) for a in g.get("do", [])]
    reports = receipt.get("reports")
    _require(isinstance(reports, list) and len(reports) == len(actions), "Expected one report per action")
    nodes = {n["path"]: n for n in before["nodes"]}
    later = []
    for (i, action), report in zip(actions, reports):
        cap = nodes[action["target"]]["actions"][action["op"]]
        sample = scene
        if i and action["op"] in ("reach", "go") and "ref" in action:
            # A point may move after the opening sample. Check the arithmetic against the reported
            # group-start goal, and expose the references the caller must verify independently.
            ref = action["ref"]
            later.append(dict(step=i, ref=ref))
            sample = dict(objects={ref: dict(position_m=report["goal"])})
        expected = _recompute(i, action, cap, sample, report)
        if i == partial:
            _require(expected["actual"] is not None, "Missing partial measurement", step=i)
            expected["status"] = "interrupted"
        else:
            _require(expected["status"] == "succeeded", "Incomplete action", step=i)
        _require(_same(expected, report), "Inconsistent action or measurement", step=i)
    return dict(elapsed_ms=receipt["elapsed_ms"], reports=len(reports), later_references=later)


def verify_success(before, source, receipt, after, *, request_id, syntax="rcl"):
    """Match a completed receipt to its request, observations, clock and measurements.

    This requires the original capability tolerances. Later group-start references
    need separate observations to establish where those targets actually were.
    """
    try:
        _require(isinstance(receipt, dict) and receipt.get("status") == "succeeded" and "error" not in receipt,
                 "Only a reported success can be checked for completion")
        groups, ms = _request(before, source, receipt, after, request_id, syntax)
        _require(receipt["elapsed_ms"] == ms, "Elapsed time disagrees with the program")
        return _reports(before, receipt, groups)
    except RCLError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, IndexError, OverflowError, RecursionError) as exc:
        raise RCLError("RECEIPT", "Malformed observations or measurement evidence") from exc


def verify_revision(before, source, receipt, after, *, request_id, syntax="rcl"):
    """Check a stale rejection or the measured prefix of a superseded program.

    Use clocked observations from one session. This does not confirm that
    the replacement instruction was followed or that the robot is stationary.
    """
    try:
        groups, _ = _request(before, source, receipt, after, request_id, syntax)
        _require(before["profile"] != PROFILE and
                 after.get("instruction_revision", 0) > before.get("instruction_revision", 0),
                 "Expected a newer instruction and a scene clock")
        error, elapsed = receipt["error"], receipt["elapsed_ms"]
        _require(error["code"] == "STALE", "Expected a stale receipt")
        step = error.get("step", 0)
        _require(type(step) is int and 0 <= step < len(groups), "Invalid interruption step")
        if receipt["status"] == "rejected":
            _require(not step and not elapsed, "A rejected request cannot advance")
            return dict(_reports(before, receipt, []), completed_groups=0, interrupted_ms=0)
        _require(receipt["status"] == "interrupted" and elapsed and "step" in error,
                 "Expected interruption of a started program")
        prior = sum(max((a["ms"] for a in g.get("do", [])), default=g.get("wait_ms"))
                    for g in groups[:step])
        part = elapsed - prior
        if part == 0:
            return dict(_reports(before, receipt, groups[:step]), completed_groups=step, interrupted_ms=0)
        actions = groups[step].get("do", [])
        nodes = {n["path"]: n for n in before["nodes"]}
        _require(actions and 0 < part < actions[0]["ms"] and all(
            a["op"] == "move" and a["ms"] == actions[0]["ms"] and
            nodes[a["target"]]["actions"]["move"].get("revision_tick_ms") == before["scene"]["tick_ms"]
            for a in actions), "Not a partial streamed move", step=step)
        return dict(_reports(before, receipt, groups[:step+1], partial=step),
                    completed_groups=step, interrupted_ms=part)
    except RCLError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, IndexError, OverflowError, RecursionError) as exc:
        raise RCLError("RECEIPT", "Malformed observations or measurement evidence") from exc
