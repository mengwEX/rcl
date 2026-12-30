"""Position versus orientation preference for a point-only reach, on a bare X5."""

import argparse
import gzip
import json
import math
import random
import statistics
from itertools import product
from pathlib import Path

import numpy as np

from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.pose import angle

from ..robodojo.simulators import Isaac, MuJoCo, start_isaac
from .assets import DEFAULT
from .report import HERE, read, require, table
from .workcell import SIDES, CalibratedX5, Driver, home

WEIGHTS = (0.12, 0.005)
GRID = (0.12, 0.05, 0.02, 0.005, 0.0)
SEEDS = range(3000, 3120)
SETTLE = range(3400, 3520)
FACTORS = ((0.12, 0), (0.12, 2), (0.005, 0), (0.005, 2))


def inputs(development, seeds=SEEDS):
    if development:
        for i, target in enumerate(product((-450, -400, -350), (-45, -10, 15), (1010, 1040, 1070))):
            yield i, "left", list(target)
    else:
        for seed in seeds:
            rng = random.Random(seed)
            side = seed % 2
            x = (-300, 300)[side]+rng.randint(-155, 155)
            yield seed, SIDES[side], [x, rng.randint(-80, 25), rng.randint(1000, 1075)]


def trial(rig, robot, side, target, weight, settle=0):
    rig.initialize(home())
    driver = Driver(rig, robot, point_weight=weight, settle_ticks=settle)
    host = Adapter(driver)
    source = f"{side}.tool.reach_mm({','.join(map(str, target))},800ms)"
    before = driver.state()
    token = host.observe()["snapshot"]
    reply = host.run("point", token, source, syntax=COMPACT)
    require(reply["elapsed_ms"] == 800 and len(reply["reports"]) == 1, "Incomplete point trial")
    after = driver.state()
    for k in ("before", "after"):
        reply.pop(k)
    return dict(weight=weight, source=source, start=before, end=after, receipt=reply, joints=driver.trace)


def values(run, side, target):
    final = run["end"][side]
    error = math.dist([x/1000 for x in target], final["position_m"])
    drift = math.degrees(angle(run["start"][side]["orientation_xyzw"], final["orientation_xyzw"]))
    report = run["receipt"]["reports"][0]
    require(math.isclose(report["error"], error, abs_tol=1e-10), "Inconsistent endpoint")
    require(len(run["joints"]) == 21 and np.isfinite(run["joints"]).all(), "Invalid joint trace")
    require((run["receipt"]["status"] == "succeeded") == (error <= 0.015), "Inconsistent pass")
    return error*1000, drift


def summary(rows, weights):
    for i, w in enumerate(weights):
        trials = [r["runs"][i] for r in rows]
        params = dict(rotation_weight=w)
        if isinstance(w, tuple):
            params = dict(rotation_weight=w[0], settle_ticks=w[1])
            require(all((run["weight"], run["settle_ticks"]) == w for run in trials), "Different factors")
        else:
            require(all(run["weight"] == w for run in trials), "Different control weight")
        mm, deg = zip(*(values(run, row["side"], row["target"]) for run, row in zip(trials, rows)))
        base = [r["runs"][0]["receipt"]["status"] == "succeeded" for r in rows]
        require(all(r["source"] == row["runs"][0]["source"] for r, row in zip(trials, rows)), "Program changed")
        yield dict(**params, trials=len(rows), within_15mm=sum(m <= 15 for m in mm),
                   gained=sum(not ok and m <= 15 for ok, m in zip(base, mm)),
                   lost=sum(ok and m > 15 for ok, m in zip(base, mm)),
                   within_15mm_and_5deg=sum(m <= 15 and a <= 5 for m, a in zip(mm, deg)),
                   mean_mm=round(statistics.mean(mm), 4), max_mm=round(max(mm), 4),
                   mean_deg=round(statistics.mean(deg), 4), max_deg=round(max(deg), 4))


def run(args):
    weights = GRID if args.development else WEIGHTS
    name = "pointing-"+args.backend+("-dev" if args.development else "")
    seeds = SEEDS
    if args.settling:
        weights = FACTORS
        name = "settling-"+args.backend
        seeds = SETTLE
    path = args.root/(name+".jsonl.gz")
    if args.audit:
        rows = list(read(path))
        require([(r["seed"], r["side"], r["target"]) for r in rows] == list(inputs(args.development, seeds)),
                "Different targets")
    else:
        robot = CalibratedX5(args.raw, args.dojo)
        rig = Isaac(robot, args.dojo) if args.backend == "isaac" else MuJoCo(robot)
        rows = []
        for seed, side, target in inputs(args.development, seeds):
            # Alternate the first condition to expose simulator reset leakage.
            if args.settling:
                k = seed//2 % len(weights)
                order = weights[k:]+weights[:k]
                result = {w: dict(trial(rig, robot, side, target, *w), settle_ticks=w[1]) for w in order}
            else:
                order = weights if (seed//2) % 2 else reversed(weights)
                result = {w: trial(rig, robot, side, target, w) for w in order}
            rows.append(dict(seed=seed, side=side, target=target, runs=[result[w] for w in weights]))
            if len(rows) % 20 == 0:
                print(len(rows), "points complete", flush=True)
        args.root.mkdir(exist_ok=True, parents=True)
        with gzip.GzipFile(filename=str(path), mode="xb", mtime=0) as stream:
            for row in rows:
                stream.write((json.dumps(row, allow_nan=False, separators=(",", ":"))+"\n").encode())
    data = table(list(summary(rows, weights)))
    csv_path = args.root/(name+".csv")
    if args.audit:
        require(data == csv_path.read_text(), "Different summary")
    else:
        with csv_path.open("x") as stream:
            stream.write(data)
    print(data, flush=True)
    print("RCL_POINTING_COMPLETE", name, len(rows), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=HERE)
    p.add_argument("--backend", choices=("mujoco", "isaac"), default="mujoco")
    variant = p.add_mutually_exclusive_group()
    variant.add_argument("--development", action="store_true")
    variant.add_argument("--settling", action="store_true")
    p.add_argument("--audit", action="store_true", help="Recompute the metrics from measured endpoints")
    for key in ("raw", "dojo"):
        p.add_argument("--"+key, type=Path, default=DEFAULT)
    args = p.parse_args()
    app = start_isaac(args.dojo) if args.backend == "isaac" and not args.audit else None
    try:
        run(args)
    finally:
        if app:
            app.close(wait_for_replicator=False, skip_cleanup=True)
