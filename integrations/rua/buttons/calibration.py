"""Recompute switch and contact evidence from raw MuJoCo samples."""

import argparse
import hashlib
import json
import math
from contextlib import ExitStack
from itertools import product
from pathlib import Path

from benchmarks.walking import dispatch, equal, read, require, save
from rcl import compile_rcl, press
from rcl.checker import validate
from rcl.compact import COMPACT, expand
from rcl.conformance import check_tree
from rcl.receipt import verify_success

from .spec import (
    BUTTONS,
    CENTERS,
    CONTACT_MN,
    DEPTH_UM,
    DRIVES,
    HOLDS,
    KEYS,
    SKEW,
    TICK,
    WINDOW,
    capability,
)

OUT = Path(__file__).resolve().parents[3] / "results" / "buttons" / "calibration.jsonl.gz"
RAILS = ((-12, 5), (14, -7), (-5, -13), (4, 9))


def call(key, hold):
    side, = (s for s, keys in BUTTONS.items() if key in keys)
    return f"{side}.tool.press_ms({key},{hold})"


def pair(keys, hold):
    left, right = keys
    return f"parallel({call(left, hold)},{call(right, hold)})"


def cases():
    for drive, rail, hold in product(DRIVES, range(-16, 17, 8), HOLDS):
        yield {"stage": "setup", "drive": drive, "offset_mm": [rail, rail], "source": pair("ad", hold)}
    for i, (rails, keys, hold) in enumerate(product(RAILS, [*KEYS, "ac", "ad", "bc", "bd"], HOLDS)):
        source = call(keys, hold) if len(keys) == 1 else pair(keys[::1 if i % 2 else -1], hold)
        yield {"stage": "check", "drive": "calibrated", "offset_mm": list(rails), "source": source}


def digest(samples, poses):
    """Detect accidental edits to the archive. Re-simulation checks the underlying measurements."""
    data = json.dumps([samples, poses], allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def execute(station, host, source, *, request_id="keys"):
    require(station.tick == 0 and len(station.samples) == len(station.poses) == 1, "Expected a fresh reset")
    record = dispatch(host, source, request_id)
    return {"run": record, "samples": station.samples, "joints": station.poses,
            "sensor_sha256": digest(station.samples, station.poses)}


def same_replay(result, repeat):
    return all(equal(result[k], repeat[k]) for k in ("run", "samples", "joints"))


def boundary(tree, row, rails):
    nodes = {n["path"]: n for n in tree["nodes"]}
    scene = tree["scene"]
    require(tree["robot"] == "x5_buttons" and scene["tick_ms"] == TICK and scene["remaining_ms"] is None
            and tree["snapshot"] == f't{scene["tick"]}-r0' and set(scene["objects"]) == set(KEYS),
            "Changed station or timing")
    for side, keys in BUTTONS.items():
        node = nodes[side+".tool"]
        require(equal(node["actions"], {"press": capability(side)}), "Station contract changed")
        for key in keys:
            i = KEYS.index(key)
            x, y, z = scene["objects"][key]["position_m"]
            require(node["state"]["switches"][key] is (row[i] >= DEPTH_UM) and x == CENTERS[i]
                    and (rails is None or math.isclose(y, -.107+rails[i//2]/1000))
                    and abs((.848-z)*1e6-row[i]) <= .501, "Wrong rail or switch reading")


def inspect(result, source, *, request_id="keys", rails=None):
    """Use the unthresholded signals to independently check the full group clock."""
    step, samples, poses = result["run"], result["samples"], result["joints"]
    before, after, receipt = step["before"], step["after"], step["receipt"]
    check_tree(before)
    check_tree(after)
    require(step["source"] == source and before["scene"]["tick"] == 0 and receipt["request_id"] == request_id
            and receipt["before"] == before["snapshot"] and receipt["after"] == after["snapshot"],
            "Mismatched request or clock")
    nodes = {n["path"]: n for n in before["nodes"]}
    program = compile_rcl(expand(source, before))
    ms = validate(program, before)
    require(type(receipt["elapsed_ms"]) is int and result["sensor_sha256"] == digest(samples, poses)
            and receipt["elapsed_ms"] == ms == (len(samples)-1)*TICK == after["scene"]["tick"]*TICK
            and ms == (len(poses)-1)*WINDOW and all(len(row) == 8 and all(type(v) is int for v in row)
                                                     and min(row[4:]) >= 0 for row in samples)
            and all(len(row) == 16 and all(type(v) in (float, int) and math.isfinite(v) for v in row) for row in poses),
            "Incomplete switch, load or joint samples")
    boundary(before, samples[0], rails)
    boundary(after, samples[-1], rails)
    expected, measured = [], []
    t = 0
    for num, group in enumerate(program["steps"]):
        actions = group.get("do", [])
        span = max((a["ms"] for a in actions), default=group.get("wait_ms"))
        end = t+span//TICK
        rows = samples[t:end+1]
        selected = set()
        pair_reports = []
        for action in actions:
            key = KEYS.index(action["ref"])
            selected.add(key)
            active = [r[key] >= DEPTH_UM for r in rows]
            contact = [r[4+key] >= CONTACT_MN for r in rows]
            cap = nodes[action["target"]]["actions"]["press"]
            report = press.report(num, action, cap, TICK, {"active_samples": active, "contact_samples": contact})
            expected.append(report)
            pair_reports.append(report)
        require(not any(r[i] >= DEPTH_UM or r[i+4] >= CONTACT_MN
                        for i in set(range(4))-selected for r in rows), "Unexpected key or contact")
        if len(actions) == 2 and all(r["status"] == "succeeded" for r in pair_reports):
            measured.append(press.skew_ms(*pair_reports, TICK))
            if measured[-1] > SKEW:
                for item in pair_reports:
                    item["status"] = "failed"
        t = end
    require(equal(receipt["reports"], expected), "Wrong feedback or contact")
    passed = all(r["status"] == "succeeded" for r in expected)
    if passed:
        verify_success(before, source, receipt, after, request_id=request_id, syntax=COMPACT)
    else:
        require(receipt["status"] == "failed" and receipt["error"]["code"] == "OUT_OF_TOLERANCE"
                and len(program["steps"]) == 1, "Unexpected controller fault")
    activations = [sum(high and not previous for previous, high in zip(r["active_samples"], r["active_samples"][1:]))
                   for r in expected]
    return {"passed": passed, "max_error_ms": max((r["error"] for r in expected), default=None),
            "skew_ms": max(measured, default=None), "retrigger": any(n > 1 for n in activations),
            "peak_um": max(max(row[:4]) for row in samples), "peak_mn": max(max(row[4:]) for row in samples)}


def trial(station, case):
    host = station.reset(offset_mm=case["offset_mm"])
    return {"case": case, **execute(station, host, case["source"])}


def summarize(measures):
    return {"tasks": len(measures), "passed": sum(m["passed"] for m in measures),
            "retrigger": sum(m["retrigger"] for m in measures),
            **{k: max((m[k] for m in measures if m[k] is not None), default=None)
               for k in ("max_error_ms", "skew_ms", "peak_um", "peak_mn")}}


def audit(path, get=None):
    groups = {}
    for case, row in zip(cases(), read(path), strict=True):
        require(equal(row["case"], case), "Changed calibration schedule")
        measures = inspect(row, case["source"], rails=case["offset_mm"])
        if get:
            require(same_replay(row, trial(get(case), case)), "Different physical replay")
        groups.setdefault((case["stage"], case["drive"]), []).append(measures)
    return {f"{stage}/{drive}": summarize(v) for (stage, drive), v in groups.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["run", "replay", "audit"])
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    with ExitStack() as stack:
        stations = {}

        def get(case):
            from .device import Station

            drive = case["drive"]
            if drive not in stations:
                stations[drive] = Station(drive=drive)
                stack.callback(stations[drive].close)
            return stations[drive]

        if args.action == "run":
            def rows():
                for i, case in enumerate(cases()):
                    row = trial(get(case), case)
                    metrics = inspect(row, case["source"], rails=case["offset_mm"])
                    if i % 12 == 0:
                        print(i, case["drive"], metrics["passed"], flush=True)
                    yield row
            save(args.out, rows())
        print(json.dumps(audit(args.out, get if args.action == "replay" else None), indent=2))


if __name__ == "__main__":
    main()
