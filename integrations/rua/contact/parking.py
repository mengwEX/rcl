"""Compare a moving idle-hand reference with fixed world-frame alternatives on Push."""

import argparse
import gc
import itertools
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..report import read, require
from ..rsi import fingerprint, save_rows
from .evidence import ROOT
from .hands_calibration import ROBOTS, evaluate, score, verify

TRAIN, CHECK = tuple(range(14880, 14904)), tuple(range(14912, 14944))
GRID = [None]+[list(v) for v in itertools.product((.24, .35, .46), (.19, .33, .47, .61), (.96, 1.13))]


def measure(job):
    from rcl.sim import Humanoid
    robot, stroke, park, seeds = job
    with Humanoid("push", robot, seeds[0], sweep=stroke, two_hands=True, park_m=park) as sim:
        rows = [evaluate(sim, seed) for seed in seeds]
    del sim
    gc.collect()
    return dict(park_m=park, rows=rows)


def priority(r, seeds):
    data = score(r, seeds)
    return data["drops"], -data["strict"], -min(data["wins"].values()), data["best_mm"]


def calibrate(robot, stroke, get):
    data = get("fit", GRID, TRAIN)
    require([r["park_m"] for r in data] == GRID, "Changed guard grid")
    best = sorted(data[1:], key=lambda r: priority(r, TRAIN))[:5]
    options = [None]+[r["park_m"] for r in best]
    compare = get("check", options, CHECK)
    require([r["park_m"] for r in compare] == options, "Changed guard shortlist")
    base = score(compare[0], CHECK)
    selected = min(compare[1:], key=lambda r: priority(r, CHECK))
    candidate = score(selected, CHECK)
    accept = candidate["strict"] >= base["strict"]+3 and candidate["drops"] <= base["drops"]
    return dict(robot=robot, stroke=stroke, fit=data, check=compare, base=base, candidate=candidate,
                selected=selected["park_m"] if accept else None)


def select(data, profiles):
    require([d["robot"] for d in data] == list(ROBOTS), "Wrong robot order")
    result = {}
    for d in data:
        robot = d["robot"]
        expected = calibrate(robot, profiles[robot], lambda key, options, split: d[key])
        require(d == expected, "Changed parking calibration")
        result[robot] = dict(robot=robot, policy="reach_double_absolute", sweep=d["stroke"], park_m=d["selected"])
    return dict(profiles=result, digest=fingerprint(data))


def fit(profiles, workers):
    with ProcessPoolExecutor(max_workers=workers) as pool:
        def run(robot):
            stroke = profiles[robot]
            def generate(name, options, seeds):
                records = []
                for i, r in enumerate(pool.map(measure, [(robot, stroke, park, seeds) for park in options])):
                    print(robot, name, i+1, len(options), r["park_m"], score(r, seeds), flush=True)
                    records.append(r)
                return records
            return calibrate(robot, stroke, generate)
        return [run(r) for r in ROBOTS]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("fit", "audit", "replay"))
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--archive", type=Path, default=ROOT/"parking.jsonl.gz")
    args = p.parse_args()
    profiles = verify(list(read(ROOT/"hands-calibration.jsonl.gz")))["profiles"]
    if args.command == "fit":
        rows = fit(profiles, args.workers)
        select(rows, profiles)
        save_rows(args.archive, rows)
    rows = list(read(args.archive))
    print(select(rows, profiles))
    if args.command == "replay":
        require(fit(profiles, args.workers) == rows, "Changed trajectories")


if __name__ == "__main__":
    main()
