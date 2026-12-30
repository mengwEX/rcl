"""Play generated RCL in an empty, camera-free X5 workcell and measure both tools."""

import argparse
import csv
import gzip
import io
import json
import math
import traceback
from pathlib import Path

import numpy as np

from rcl import dual

from .policy.RCL.features import HORIZON
from .policy.RCL.motion import align, as_rows, errors, observe
from .simulators import Isaac, MuJoCo, start_isaac
from .x5 import STEP_SECONDS, SUBSTEPS, X5

UNITS = np.array([1000, 180/math.pi, 100])
LABELS = ("mm", "deg", "pp")
TOLERANCE = np.array([0.015, 0.1, 0.08])


def replay(rig, robot, row):
    initial = align(row["observed"])
    tree = observe(initial)
    goals = np.asarray([as_rows(s) for s in dual.plan(row["source"], tree)])
    if len(goals) != HORIZON:
        raise ValueError("Unexpected reference duration")
    rig.initialize(robot.initial(np.asarray(row["joint"], dtype=float)))
    before = rig.measure()
    trace = []
    for goal in goals:
        control = robot.controls(rig.joints(), goal)
        rig.advance(control)
        trace.append(dict(joint=rig.joints().tolist(), measured=rig.measure().tolist(),
                          command=control.tolist()))
    return dict(episode=row["episode"], frame=row["frame"], task=row["task"],
                start=before.tolist(), trace=trace)


def evaluate(row, recording):
    if any(row[k] != recording[k] for k in ("episode", "frame", "task")):
        raise ValueError("Measurement and source IDs differ")
    initial = align(row["observed"])
    goals = np.asarray([as_rows(s) for s in dual.plan(row["source"], observe(initial))])
    observed = np.asarray([s["measured"] for s in recording["trace"]])
    if observed.shape != goals.shape or not np.isfinite(observed).all():
        raise ValueError("Incomplete feedback")
    err = errors(observed, goals)
    start = errors(np.asarray(recording["start"]), initial)
    if not np.isfinite(err).all() or not np.isfinite(start).all():
        raise ValueError("Invalid measurement")
    ok = err[-1] <= TOLERANCE
    metrics = dict(episode=row["episode"], task=row["task"], frame=row["frame"],
                   pose_ok=int(ok[:, :2].all()), grip_ok=int(ok[:, 2].all()), full_ok=int(ok.all()))
    for key, values in (("initial", start), ("mean", err), ("last", err[-1])):
        metrics.update({f"{key}_{k}": round(float(v), 6)
                        for k, v in zip(LABELS, (values*UNITS).reshape(-1, 3).mean(0))})
    return metrics, err*UNITS, start*UNITS


def summarize(data, records):
    if len(data) != len(records) or not data:
        raise ValueError("Incomplete measurement archive")
    metrics, errs, starts = zip(*(evaluate(r, rec) for r, rec in zip(data, records)))
    values = np.asarray(errs)
    final = values[:, -1].reshape(-1, 3)
    values = values.reshape(-1, 3)
    summary = dict(windows=len(records), arm_ticks=len(values), physics_steps=len(records)*HORIZON*SUBSTEPS,
                   seconds_per_window=STEP_SECONDS*HORIZON*SUBSTEPS,
                   limits=dict(zip(LABELS, (TOLERANCE*UNITS).tolist())))
    for key in ("pose_ok", "grip_ok", "full_ok"):
        summary[key] = sum(m[key] for m in metrics)
    for key, array in (("initial", np.array(starts).reshape(-1, 3)),
                       ("all", values), ("final", final)):
        summary[key] = {metric: dict(zip(LABELS, nums.tolist())) for metric, nums in
                        (("mean", array.mean(0)), ("p95", np.percentile(array, 95, axis=0)),
                         ("max", array.max(0)))}
    return summary, metrics


def run(args):
    data = [json.loads(s) for s in args.inputs.read_text().splitlines()]
    if not data or len({d["episode"] for d in data}) != len(data):
        raise ValueError("No episodes or duplicate ID")
    folder = args.out
    folder.mkdir(parents=True, exist_ok=False)
    robot = X5(args.raw, args.dojo)
    rig = Isaac(robot, args.dojo) if args.backend == "isaac" else MuJoCo(robot)
    records = []
    with gzip.GzipFile(filename=str(folder / "measurements.jsonl.gz"), mode="xb", mtime=0) as fp:
        with io.TextIOWrapper(fp, encoding="utf-8") as stream:
            for i, trial in enumerate(data, start=1):
                rec = replay(rig, robot, trial)
                print(json.dumps(rec, allow_nan=False, separators=(",", ":")), file=stream)
                records.append(rec)
                if i % 50 == 0:
                    print(args.backend, i, "of", len(data), flush=True)
    summary, metrics = summarize(data, records)
    summary["backend"] = args.backend
    with (folder / "windows.csv").open("x", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=metrics[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(metrics)
    (folder / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False)+"\n")
    print("RCL_TRACKING_COMPLETE", args.backend, len(data), summary["full_ok"], flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--backend", required=True, choices=("mujoco", "isaac"))
    for key in ("inputs", "raw", "dojo", "out"):
        p.add_argument("--"+key, required=True, type=Path)
    args = p.parse_args()
    app = start_isaac(args.dojo) if args.backend == "isaac" else None
    try:
        run(args)
    except Exception:
        traceback.print_exc()
        raise
    finally:
        if app is not None:
            # Avoid the GUI/renderer cleanup path on a CPU-only worker. The wrapper
            # also checks the completion marker because Kit can force process exit.
            app.close(wait_for_replicator=False, skip_cleanup=True)


if __name__ == "__main__":
    main()
