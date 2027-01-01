"""Offline capability-tree and program checks. Never imports a user driver."""

import argparse
import json
import math
import re
import sys
from pathlib import Path

from . import landing
from .checker import validate
from .clamp import check_clamp
from .compact import COMPACT, catalog, expand
from .hand import direction_names
from .handling import capabilities as check_handling
from .language import DIRECTIONS, NAME, RCLError, compile_rcl
from .pose import unit
from .press import check_press
from .profiles import DUAL_PROFILE, PROFILE, SCENE_PROFILE, operations
from .sweep import check_approach, check_sweep

PATH = re.compile(r"[a-z][a-z0-9_]*(?:[.][a-z][a-z0-9_]*)*")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _positive(value):
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def _xyz(values, length=3):
    return (isinstance(values, list) and len(values) == length and
            all(type(v) in (int, float) and math.isfinite(v) for v in values))


def _capability(path, op, cap, paths, tick):
    key = f"{path}.{op}"
    lo, hi = cap["min_ms"], cap["max_ms"]
    _require(type(lo) is int and type(hi) is int and 1 <= lo <= hi <= 10000 and
             (lo + tick - 1) // tick * tick <= hi, f"{key}: unusable time range")
    if "default_ms" in cap:
        default = cap["default_ms"]
        _require(type(default) is int and lo <= default <= hi and default % tick == 0,
                 f"{key}: invalid compact default")
    _require(type(cap["enabled"]) is bool and
             (("reason" not in cap) if cap["enabled"] else bool(cap.get("reason"))),
             f"{key}: check enabled and reason")
    locks = cap["locks"]
    _require(isinstance(locks, list) and locks and len(set(locks)) == len(locks) and
             set(locks) <= paths, f"{key}: missing, duplicate or unknown resource lock")
    _require(any(lock == "body" or (path + ".").startswith(lock + ".") for lock in locks),
             f"{key}: lock must cover the target")
    if op in ("move", "step"):
        directions = cap["directions"]
        _require(isinstance(directions, list) and directions and all(isinstance(d, str) for d in directions) and
                 len(set(directions)) == len(directions) and set(directions) <= DIRECTIONS.keys() and
                 cap["frame"] in ("body", "hand") and _positive(cap["max_m"]),
                 f"{key}: invalid translation")
        if "min_m" in cap:
            _require(_positive(cap["min_m"]) and cap["min_m"] <= cap["max_m"],
                     f"{key}: invalid minimum translation")
    if op in ("move", "step", "reach", "path", "pose", "go"):
        _require(_positive(cap["tolerance_m"]), f"{key}: invalid position tolerance")
    if op == "rotate":
        _require(cap["axes"] and set(cap["axes"]) <= {"x", "y", "z"} and cap["frame"] == "body"
                 and 0 < cap["max_rad"] <= math.pi and _positive(cap["tolerance_rad"]),
                 f"{key}: invalid rotation")
    if op == "curl":
        _require(0 <= cap["min_fraction"] <= cap["max_fraction"] <= 1 and
                 _positive(cap["tolerance_fraction"]), f"{key}: invalid closure")
    if op == "pose":
        _require(_positive(cap["tolerance_rad"]), f"{key}: invalid angle tolerance")
    if op == "go":
        _require(path == "body" and cap["frame"] == "world" and _xyz(cap["low_xy_m"], 2)
                 and _xyz(cap["high_xy_m"], 2)
                 and all(l <= h for l, h in zip(cap["low_xy_m"], cap["high_xy_m"])),
                 f"{key}: invalid planar workspace")
    if op in ("reach", "path", "pose"):
        _require(cap["frame"] == "world" and _xyz(cap["low_m"]) and _xyz(cap["high_m"])
                 and all(l <= h for l, h in zip(cap["low_m"], cap["high_m"])),
                 f"{key}: invalid workspace")
    if op == "reach":
        _require("move_from_mm" not in cap or cap["move_from_mm"] is True,
                 f"{key}: move_from_mm must be an explicit opt-in")
        _require(cap["modes"] and set(cap["modes"]) <= {"linear", "track"},
                 f"{key}: invalid interpolation modes")
    if op == "path":
        segment = cap["min_segment_ms"]
        _require(2 <= cap["max_points"] <= 8 and type(segment) is int and segment > 0 and
                 2 * ((segment + tick - 1) // tick) * tick <= hi and _positive(cap["max_via_error_m"]),
                 f"{key}: invalid path bounds")
    if op == "step":
        side = path.split(".")[0]
        _require(path in ("left.foot", "right.foot") and "body" in locks and
                 set(cap["directions"]) <= {"forward", "back", side},
                 f"{key}: invalid foot or support lock")
    if op == "stand":
        _require(path == "body" and 0 < cap["settle_ms"] <= lo and
                 _positive(cap["min_head_m"]) and -1 <= cap["min_upright"] <= 1,
                 f"{key}: invalid stand criteria")


def check_tree(tree):
    """Cross-field checks in addition to the structural JSON Schema."""
    profile = tree["profile"]
    ops = operations(profile)
    _require(ops and tree["robot"] and tree["snapshot"], "Missing profile, robot or snapshot")
    if "instruction_revision" in tree:
        revision = tree["instruction_revision"]
        _require(type(revision) is int and 1 <= revision <= 2**53 - 1, "Invalid instruction revision")
    _require("quoted_names" not in tree or tree["quoted_names"] is True, "Expected explicit quoted_names opt-in")
    if "wait_remaining" in tree:
        _require(tree["wait_remaining"] is True and profile != PROFILE and
                 tree.get("scene", {}).get("remaining_ms") is not None,
                 "Remaining wait requires an advertised finite clock")
    json.dumps(tree, allow_nan=False)
    nodes = tree["nodes"]
    paths = {n["path"] for n in nodes}
    _require(len(paths) == len(nodes) and "body" in paths, "Expected distinct nodes and one body")
    tick = 1
    if profile != PROFILE:
        scene = tree["scene"]
        tick, remaining = scene["tick_ms"], scene["remaining_ms"]
        _require(type(tick) is int and 1 <= tick <= 10000 and type(scene["tick"]) is int
                 and scene["tick"] >= 0, "Invalid scene clock")
        _require(remaining is None or (type(remaining) is int and remaining >= 0
                                       and not remaining % tick), "Invalid deadline")
        _require(scene["frame"] == "world" and _xyz(scene["body_origin_m"]) and
                 math.isfinite(scene["body_yaw_rad"]), "Invalid base frame")
        if profile == SCENE_PROFILE:
            _require(math.isfinite(scene["head_height_m"]), "Missing head measurement")
        for name, obj in scene["objects"].items():
            _require(NAME.fullmatch(name) and obj["role"] in ("object", "target")
                     and _xyz(obj["position_m"]), f"Invalid scene reference {name}")
            if "tags" in obj:
                tags = obj["tags"]
                _require(isinstance(tags, list) and 1 <= len(tags) <= 16 and
                         all(isinstance(s, str) and NAME.fullmatch(s) and len(s) <= 48 for s in tags) and
                         len(set(tags)) == len(tags), f"Invalid scene tags for {name}")
            if "anchor" in obj:
                anchor = obj["anchor"]
                _require(obj["role"] == "target" and isinstance(anchor, dict)
                         and set(anchor) == {"object", "offset_m"} and isinstance(anchor["object"], str)
                         and _xyz(anchor["offset_m"]), f"Invalid target anchor {name}")
                parent = scene["objects"].get(anchor["object"])
                _require(parent is not None and parent.get("role") == "object" and _xyz(parent.get("position_m")),
                         f"Unknown anchor object for {name}")
                expected = [x+d for x, d in zip(parent["position_m"], anchor["offset_m"])]
                _require(math.dist(expected, obj["position_m"]) <= 1e-6, f"Inconsistent anchored point {name}")
        for name, obj in scene["sites"].items():
            _require(name in paths and NAME.fullmatch(obj["site"]) and _xyz(obj["position_m"]),
                     f"Invalid scene site {name}")
    else:
        _require("scene" not in tree, "0.1 tree cannot contain a scene")
    for node in nodes:
        path = node["path"]
        _require(PATH.fullmatch(path) and (path.rpartition(".")[0] or "body") in paths,
                 f"{path}: missing parent or invalid path")
        _require(NAME.fullmatch(node["role"]) and (path == "body") == (node["role"] == "body"),
                 f"{path}: invalid role")
        _require(isinstance(node["state"], dict), f"{path}: invalid state")
        if profile == DUAL_PROFILE and "pose" in node["actions"]:
            _require(path in ("left.tool", "right.tool") and path in scene["sites"],
                     f"{path}: missing world tool center")
            unit(node["state"]["orientation_xyzw"])
        for op, cap in node["actions"].items():
            _require(op in ops, f"{path}: unsupported operation {op}")
            _capability(path, op, cap, paths, tick)
            if "landing" in cap:
                _require(profile == SCENE_PROFILE and op == "step" and path in landing.FEET
                    and "body" in cap["locks"] and all(
                    foot in scene["sites"] and foot in paths and
                    any(n["path"] == foot and n["role"] == "foot" and
                        type(n["state"].get("contact")) is bool for n in nodes)
                    for foot in landing.FEET), "Landing needs two measured feet on a humanoid")
                if cap["enabled"]:
                    _require(all(n["state"]["contact"] for n in nodes if n["path"] in landing.FEET)
                             and next(n for n in nodes if n["path"] == "body")["state"].get("support") == "both",
                             "Only offer a measured step from double support")
                landing.validate(cap, tick)
            if "revision_tick_ms" in cap:
                interval = cap["revision_tick_ms"]
                _require(profile != PROFILE and op == "move" and type(interval) is int and interval == tick,
                         f"{path}: revision checks require a move on the scene clock")
            if "direction_names" in cap:
                try:
                    direction_names(node, op, cap)
                except RCLError as error:
                    raise ValueError(f"{path}: invalid finger direction names") from error
            if op == "clamp":
                check_clamp(node, cap, tick)
            if "pair_skew_ms" in cap:
                _require(op == "press", "Only measured presses can declare an edge tolerance")
            if op == "press":
                check_press(node, cap, scene)
            if op == "go":
                _require(path in scene["sites"] and scene["sites"][path]["position_m"] == scene["body_origin_m"],
                         f"{path}: go requires a measured body origin")
            if op == "path" and "approach" in cap:
                check_approach(cap["approach"], cap, tick)
            if op == "path" and "sweep" in cap:
                _require(path in scene["sites"], f"{path}: sweep requires a measured site")
                check_sweep(cap["sweep"], cap, tick)
        if "handling" in node:
            check_handling(tree, node)


def check_catalog(tree, reported):
    """Check a compact menu against a validated tree from the very same snapshot."""
    expected = catalog(tree)
    _require(isinstance(reported, dict) and reported.keys() == expected.keys(), "Catalog fields differ")
    for key in expected.keys()-{"calls"}:
        _require(type(reported[key]) is type(expected[key]) and reported[key] == expected[key],
                 f"Catalog {key} differs from observation")
    calls = reported["calls"]
    _require(isinstance(calls, dict), "Expected a map of complete action names")
    required = expected["calls"]
    missing = required.keys() - calls.keys()
    unexpected = calls.keys() - required.keys()
    _require(not missing and not unexpected,
             f"Catalog names differ. Missing {sorted(missing)}, unexpected {sorted(unexpected)}")
    for name, spec in required.items():
        entry = calls[name]
        _require(isinstance(entry, dict) and entry.keys() == spec.keys(), f"{name}: catalog fields differ")
        for field, value in spec.items():
            given = entry[field]
            if field in ("min_mm", "max_mm", "tolerance_mm"):
                _require(_positive(given) and given == value, f"{name}: wrong {field}, expected {value}")
                continue
            if field == "landing":
                _require(isinstance(given, dict) and given == value and
                         all(type(v) is int if key.endswith("_ms") else _positive(v) for key, v in given.items()),
                         f"{name}: wrong landing limits")
                continue
            if field == "locks":
                _require(isinstance(given, list) and all(isinstance(v, str) for v in given),
                         f"{name}: expected lock names")
                given, value = sorted(given), sorted(value)
            if field in ("holds_ms", "contact_window_ms"):
                _require(isinstance(given, list) and all(type(v) is int for v in given),
                         f"{name}: expected integer milliseconds")
            _require(type(given) is type(value) and given == value, f"{name}: wrong {field}, expected {value}")


def check_durations(tree, view, *, window_ms=None):
    """Check the complete timing view against the original tree and requested window."""
    from .usage import durations

    def compare(actual, expected, path):
        # JSON booleans, integers and floating point values can compare equal in Python.
        _require(type(actual) is type(expected), f"{path}: expected {type(expected).__name__}")
        if isinstance(expected, dict):
            _require(actual.keys() == expected.keys(), f"{path}: missing or unexpected keys")
            for key, value in expected.items():
                compare(actual[key], value, f"{path}.{key}")
        else:
            _require(actual == expected, f"{path}: expected {expected!r}")

    compare(view, durations(tree, window_ms=window_ms), "durations")


def check_schema(value, name):
    """Validate the published JSON structure offline, including installed wheels."""
    try:
        from jsonschema import Draft202012Validator
    except ImportError as exc:
        raise ValueError("Install the schema extra with pip install '.[schema]'") from exc
    if name not in ("tree", "program", "receipt", "catalog", "durations", "reference-log", "wait-trace"):
        raise ValueError("Unknown schema")
    root = Path(__file__).resolve().parent
    folder = root / "schemas" if (root / "schemas").is_dir() else root.parent / "schemas"
    schema = json.loads((folder / f"{name}.schema.json").read_text(encoding="utf-8"))
    error = next(Draft202012Validator(schema).iter_errors(value), None)
    if error:
        raise ValueError(f"{name}{error.json_path}: {error.message}")


def _distinct(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("Duplicate field in JSON evidence")
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tree", type=Path, help="Recorded observe() response in JSON")
    parser.add_argument("sources", type=Path, nargs="*", help="Optional RCL programs")
    parser.add_argument("--schema", action="store_true", help="Also validate the JSON Schemas (jsonschema)")
    menus = parser.add_mutually_exclusive_group()
    menus.add_argument("--catalog", type=Path, help="Check a catalog response from the same snapshot")
    menus.add_argument("--emit-catalog", type=Path, help="Create a reference compact catalog for the tree")
    menus.add_argument("--emit-examples", type=Path, help="Create individual tree-checked compact call examples")
    timing = parser.add_mutually_exclusive_group()
    timing.add_argument("--durations", type=Path, help="Check a duration view from the same snapshot")
    timing.add_argument("--emit-durations", type=Path, help="Create reference duration templates")
    parser.add_argument("--window-ms", type=int, help="Consumer window for the duration view, in ms")
    parser.add_argument("--expect-clock", type=Path, help="Check the target times and waits of one program against JSON")
    parser.add_argument("--receipt", type=Path, help="Check a receipt for exactly one program. Require success by default")
    parser.add_argument("--superseded", action="store_true", help="Require a stale rejection or interruption")
    parser.add_argument("--reference-log", type=Path, help="Check all later reach and go references at group start")
    parser.add_argument("--wait-trace", type=Path, help="Check sampled positions during a completed wait-only batch")
    parser.add_argument("--wait-path", action="append", help="Measured site to check, repeat for each required path")
    parser.add_argument("--max-drift-m", type=float, help="Maximum displacement in metres during the wait")
    parser.add_argument("--after", type=Path, help="Next observed tree for --receipt")
    parser.add_argument("--request-id", help="Original request ID for --receipt")
    parser.add_argument("--syntax", choices=("rcl", COMPACT), default="rcl")
    args = parser.parse_args()
    if args.window_ms is not None and not (args.durations or args.emit_durations):
        parser.error("--window-ms requires --durations or --emit-durations")
    if args.expect_clock and len(args.sources) != 1:
        parser.error("--expect-clock requires one program")
    audit = (args.receipt, args.after, args.request_id)
    if args.superseded and not args.receipt:
        parser.error("--superseded requires --receipt")
    if args.reference_log and not args.receipt:
        parser.error("--reference-log requires --receipt")
    waiting = (args.wait_trace, args.wait_path, args.max_drift_m)
    if any(x is not None for x in waiting) and (
            None in waiting or not args.receipt or args.superseded or args.reference_log):
        parser.error("Use --wait-trace, --wait-path and --max-drift-m together with a completed wait receipt")
    if any(item is not None for item in audit) and (not all(audit) or len(args.sources) != 1):
        parser.error("Use one program together with --receipt, --after and --request-id")
    try:
        tree = json.loads(args.tree.read_text(encoding="utf-8"), object_pairs_hook=_distinct)
        if args.schema:
            check_schema(tree, "tree")
        check_tree(tree)
        if args.catalog:
            menu = json.loads(args.catalog.read_text(encoding="utf-8"))
            if args.schema:
                check_schema(menu, "catalog")
            check_catalog(tree, menu)
            print(f"{args.catalog}: {len(menu['calls'])} compact calls match this snapshot")
        if args.durations:
            view = json.loads(args.durations.read_text(encoding="utf-8"))
            if args.schema:
                check_schema(view, "durations")
            check_durations(tree, view, window_ms=args.window_ms)
            print(f"{args.durations}: {len(view['calls'])} motion timings match this snapshot")
        for path in args.sources:
            source = path.read_text(encoding="utf-8")
            program = compile_rcl(expand(source, tree) if args.syntax == COMPACT else source)
            if args.schema:
                check_schema(program, "program")
            ms = validate(program, tree)
            if args.expect_clock:
                from .language import MAX_BYTES
                from .timeline import check_clock, read_clock
                with args.expect_clock.open(encoding="utf-8", newline="") as stream:
                    expected = read_clock(stream.read(MAX_BYTES + 1))
                check_clock(expected, program)
                print(f"{args.expect_clock}: target times and waits match")
            print(f"{path}: valid for this snapshot, {ms} ms")
            if args.receipt:
                from .receipt import verify_revision, verify_success, verify_wait
                receipt = json.loads(args.receipt.read_text(encoding="utf-8"), object_pairs_hook=_distinct)
                after = json.loads(args.after.read_text(encoding="utf-8"), object_pairs_hook=_distinct)
                log = None
                if args.reference_log:
                    log = json.loads(args.reference_log.read_text(encoding="utf-8"), object_pairs_hook=_distinct)
                    if not isinstance(log, dict):
                        raise ValueError("Expected a reference log object")
                    if args.schema:
                        check_schema(log, "reference-log")
                if args.schema:
                    check_schema(receipt, "receipt")
                    check_schema(after, "tree")
                if args.wait_trace:
                    trace = json.loads(args.wait_trace.read_text(encoding="utf-8"), object_pairs_hook=_distinct)
                    if args.schema:
                        check_schema(trace, "wait-trace")
                    metrics = verify_wait(tree, source, receipt, after, request_id=args.request_id,
                                          syntax=args.syntax, trace=trace, paths=args.wait_path,
                                          max_drift_m=args.max_drift_m)
                    print(json.dumps(metrics, allow_nan=False))
                    if not metrics["within_limit"]:
                        raise RCLError("OUT_OF_TOLERANCE", "Measured displacement exceeded the wait limit")
                    continue
                verify = verify_revision if args.superseded else verify_success
                checked = verify(tree, source, receipt, after, request_id=args.request_id, syntax=args.syntax,
                                 reference_log=log)
                print(f"{args.receipt}: {checked['reports']} reports consistent with {args.request_id}")
                if log is not None:
                    count = len(checked["sampled_references"])
                    print(f"{args.reference_log}: checked {count} later reference{'s' if count != 1 else ''}")
                if args.superseded:
                    print(f"Superseded after {checked['completed_groups']} complete groups and "
                          f"{checked['interrupted_ms']} ms of a partial group")
                for ref in checked["later_references"]:
                    print(f"Verify {ref['ref']} independently at the start of group {ref['step']}")
        if args.emit_durations:
            from .usage import durations
            view = durations(tree, window_ms=args.window_ms)
            if args.schema:
                check_schema(view, "durations")
            with args.emit_durations.open("x", encoding="utf-8") as out:
                json.dump(view, out, indent=2, ensure_ascii=False, allow_nan=False)
                out.write("\n")
        if args.emit_catalog:
            menu = catalog(tree)
            if args.schema:
                check_schema(menu, "catalog")
            with args.emit_catalog.open("x", encoding="utf-8") as out:
                json.dump(menu, out, indent=2, ensure_ascii=False, allow_nan=False)
                out.write("\n")
        if args.emit_examples:
            from .usage import examples
            sample = examples(tree)
            with args.emit_examples.open("x", encoding="utf-8") as out:
                json.dump(sample, out, indent=2, ensure_ascii=False, allow_nan=False)
                out.write("\n")
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
        error = exc.detail if isinstance(exc, RCLError) else dict(code="INPUT", message=str(exc))
        print(json.dumps(error), file=sys.stderr)
        return 2
    print(f"{tree['robot']}: {tree['profile']}, {len(tree['nodes'])} nodes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
