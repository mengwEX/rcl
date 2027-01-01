"""Read-only consistency checks for one completed RCL batch. Never dispatch or retry."""

import json
import math
import re

from . import landing, press
from .adapter import _report
from .checker import check_group, validate
from .compact import COMPACT, expand
from .conformance import _xyz, check_tree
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
    if op == "step" and "landing" in cap:
        value = report["foot_trace"]
    elif op == "clamp":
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
        if step == 0 and "foot_trace" in expected:
            landing.check_boundary(expected["foot_trace"], tree, start=True)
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


def _reference_scenes(before, receipt, groups, log):
    """Match the consumed prefix, including waits and simultaneous actions."""
    scene = before.get("scene")
    _require(scene and isinstance(log, dict) and isinstance(log.get("groups"), list),
             "Expected a clocked group reference log")
    expected = dict(request_id=receipt["request_id"], before=receipt["before"], after=receipt["after"],
                    robot=before["robot"], profile=before["profile"], tick_ms=scene["tick_ms"])
    _require(_same(expected, {k: v for k, v in log.items() if k != "groups"}), "Unrelated reference log")
    tick, rows, scenes = scene["tick"], log["groups"], {}
    for i, group in enumerate(groups):
        actions = group.get("do", [])
        names = {a["ref"] for a in actions if a["op"] in ("reach", "go") and "ref" in a}
        if i and names:
            _require(len(scenes) < len(rows), "Missing group reference sample", step=i)
            row = rows[len(scenes)]
            _require(isinstance(row, dict) and set(row) == {"step", "tick", "positions_m"} and
                     _same(i, row["step"]) and _same(tick, row["tick"]), "Incorrect group or sample tick", step=i)
            positions = row["positions_m"]
            _require(isinstance(positions, dict) and set(positions) == names and
                     all(_xyz(p) for p in positions.values()), "Expected just the referenced world points", step=i)
            scenes[i] = dict(objects={ref: dict(role=scene["objects"][ref]["role"], position_m=p)
                                      for ref, p in positions.items()})
        tick += max((a["ms"] for a in actions), default=group.get("wait_ms")) // scene["tick_ms"]
    _require(len(rows) == len(scenes), "Unexpected group reference sample")
    return scenes


def _reports(before, receipt, groups, partial=None, reference_log=None, *, after):
    scene = before.get("scene")
    actions = [(i, a) for i, g in enumerate(groups) for a in g.get("do", [])]
    reports = receipt.get("reports")
    _require(isinstance(reports, list) and len(reports) == len(actions), "Expected one report per action")
    nodes = {n["path"]: n for n in before["nodes"]}
    samples = None if reference_log is None else _reference_scenes(before, receipt, groups, reference_log)
    later, sampled = [], []
    last_landing = None
    partner = None
    for (i, action), report in zip(actions, reports):
        cap = nodes[action["target"]]["actions"][action["op"]]
        sample = scene
        if i and action["op"] in ("reach", "go") and "ref" in action:
            # A point may move after the opening sample. Check the arithmetic against the reported
            # group-start goal, and expose the references the caller must verify independently.
            ref = action["ref"]
            if samples is None:
                later.append(dict(step=i, ref=ref))
                sample = dict(objects={ref: dict(position_m=report["goal"])})
            else:
                sampled.append(dict(step=i, ref=ref))
                sample = samples[i]
                check_group([action], nodes, i, sample)
        expected = _recompute(i, action, cap, sample, report)
        if "foot_trace" in expected:
            trace = expected["foot_trace"]
            if not i:
                landing.check_boundary(trace, before, start=True)
            if last_landing is not None and last_landing[0] == i-1:
                _require(_same(last_landing[1], trace["samples"][0]), "Ankle readings changed between steps", step=i)
            if i == len(groups)-1:
                landing.check_boundary(trace, after, start=False)
                _require(next(n for n in after["nodes"] if n["path"] == "body")["state"]["support"] == "both",
                         "Missing double support after final landing", step=i)
            last_landing = i, trace["samples"][-1]
        if i == partial:
            _require(expected["actual"] is not None, "Missing partial measurement", step=i)
            expected["status"] = "interrupted"
        else:
            _require(expected["status"] == "succeeded", "Incomplete action", step=i)
        _require(_same(expected, report), "Inconsistent action or measurement", step=i)
        if action["op"] == "press":
            if i == len(groups)-1:
                final = {n["path"]: n for n in after["nodes"]}[action["target"]]
                _require(final["state"]["switches"][action["ref"]] is expected["active_samples"][-1],
                         "Changed switch after release", step=i)
            if len(groups[i]["do"]) == 2:
                if partner is None:
                    partner = expected, cap["pair_skew_ms"]
                else:
                    other, limit = partner
                    _require(press.skew_ms(other, expected, scene["tick_ms"]) <= min(limit, cap["pair_skew_ms"]),
                             "Press pair missed its timing", step=i)
                    partner = None
    _require(partner is None, "Missing partner measurement")
    result = dict(elapsed_ms=receipt["elapsed_ms"], reports=len(reports), later_references=later)
    if samples is not None:
        result["sampled_references"] = sampled
    return result


def verify_success(before, source, receipt, after, *, request_id, syntax="rcl", reference_log=None):
    """Match a completed receipt to its request, observations, clock and measurements.

    This requires the original capability tolerances. Supply reference_log for
    later targets, or inspect later_references for outstanding checks.
    """
    try:
        _require(isinstance(receipt, dict) and receipt.get("status") == "succeeded" and "error" not in receipt,
                 "Only a reported success can be checked for completion")
        groups, ms = _request(before, source, receipt, after, request_id, syntax)
        _require(receipt["elapsed_ms"] == ms, "Elapsed time disagrees with the program")
        return _reports(before, receipt, groups, reference_log=reference_log, after=after)
    except RCLError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, IndexError, OverflowError, RecursionError) as exc:
        raise RCLError("RECEIPT", "Malformed observations or measurement evidence") from exc


def verify_wait(before, source, receipt, after, *, request_id, paths, trace, max_drift_m, syntax="rcl"):
    """Measure world displacement throughout a completed wait-only batch.

    The caller chooses the sites and tolerance independently of the trace.
    An intact recording can still fail the drift limit. This check cannot
    authenticate the sensor or detect motion between controller ticks.
    """
    result = verify_success(before, source, receipt, after, request_id=request_id, syntax=syntax)
    try:
        _require(result["reports"] == 0 and before["profile"] != PROFILE,
                 "Expected only waits and a scene clock")
        _require(isinstance(paths, (list, tuple)) and 1 <= len(paths) <= 32 and
                 all(isinstance(k, str) for k in paths) and len(set(paths)) == len(paths),
                 "Choose 1 to 32 distinct measured sites")
        _require(type(max_drift_m) in (int, float) and math.isfinite(max_drift_m) and max_drift_m >= 0,
                 "Supply a finite non-negative drift limit in metres")
        start, end = before["scene"], after["scene"]
        roles, final = ({n["path"]: n["role"] for n in t["nodes"]} for t in (before, after))
        for path in paths:
            _require(roles[path] == final[path] and start["sites"][path]["site"] == end["sites"][path]["site"],
                     "The measured site changed")
        _require(isinstance(trace, dict) and set(trace) == {"request_id", "before", "after", "samples"}
                 and all(trace[k] == receipt[k] for k in ("request_id", "before", "after")),
                 "Wait samples belong to another request or observation")
        samples = trace["samples"]
        _require(isinstance(samples, list) and 0 < len(samples) == end["tick"]-start["tick"],
                 "Expected one sample per elapsed controller tick")
        peaks = {k: 0.0 for k in paths}
        ticks = {k: start["tick"] for k in paths}
        for tick, row in enumerate(samples, start["tick"]+1):
            _require(isinstance(row, dict) and set(row) == {"tick", "positions_m"}
                     and type(row["tick"]) is int and row["tick"] == tick, "Missing or out-of-order wait sample")
            positions = row["positions_m"]
            _require(isinstance(positions, dict) and positions.keys() == peaks.keys(),
                     "Missing or unexpected wait site")
            for k, xyz in positions.items():
                _require(_xyz(xyz), "Invalid world position")
                distance = math.dist(start["sites"][k]["position_m"], xyz)
                _require(math.isfinite(distance), "Invalid displacement")
                if distance > peaks[k]:
                    peaks[k], ticks[k] = distance, tick
                if tick == end["tick"]:
                    _require(math.dist(end["sites"][k]["position_m"], xyz) <= 1e-8,
                             "Last wait reading differs from the final observation")
        return dict(elapsed_ms=result["elapsed_ms"], peak_m=peaks, peak_tick=ticks,
                    max_drift_m=max_drift_m, within_limit=max(peaks.values()) <= max_drift_m)
    except RCLError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, IndexError, OverflowError, RecursionError) as exc:
        raise RCLError("RECEIPT", "Malformed world positions or wait samples") from exc


def verify_revision(before, source, receipt, after, *, request_id, syntax="rcl", reference_log=None):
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
            return dict(_reports(before, receipt, [], reference_log=reference_log, after=after),
                        completed_groups=0, interrupted_ms=0)
        _require(receipt["status"] == "interrupted" and elapsed and "step" in error,
                 "Expected interruption of a started program")
        prior = sum(max((a["ms"] for a in g.get("do", [])), default=g.get("wait_ms"))
                    for g in groups[:step])
        part = elapsed - prior
        if part == 0:
            return dict(_reports(before, receipt, groups[:step], reference_log=reference_log, after=after),
                        completed_groups=step, interrupted_ms=0)
        actions = groups[step].get("do", [])
        nodes = {n["path"]: n for n in before["nodes"]}
        _require(actions and 0 < part < actions[0]["ms"] and all(
            a["op"] == "move" and a["ms"] == actions[0]["ms"] and
            nodes[a["target"]]["actions"]["move"].get("revision_tick_ms") == before["scene"]["tick_ms"]
            for a in actions), "Not a partial streamed move", step=step)
        return dict(_reports(before, receipt, groups[:step+1], partial=step, reference_log=reference_log, after=after),
                    completed_groups=step, interrupted_ms=part)
    except RCLError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, IndexError, OverflowError, RecursionError) as exc:
        raise RCLError("RECEIPT", "Malformed observations or measurement evidence") from exc
