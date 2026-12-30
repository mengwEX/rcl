"""Device-only paired search on a native, whole-body, two-hand policy."""

import argparse
import gc
import itertools
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from rcl.compact import COMPACT

from ..report import read, require
from ..rsi import fingerprint, save_rows
from .calibration import ROBOTS, strict
from .evidence import ROOT

TRAIN = tuple(range(14800, 14824))
CHECK = tuple(range(14824, 14856))
SIDES = ("left", "right")


def initial():
    # The right hand may reset behind x=0, outside the policy's setpoint workspace.
    # A flank approach enters that workspace without a vertical waypoint over the start.
    for behind, stop, z, times in itertools.product(
            (.23, .29), (.06, .11, .16), (-.02, .02, .055),
            ([760, 720, 360, 1260], [920, 580, 420, 1380])):
        yield dict(route="flank", approach_m=behind, stop_m=stop, offset_m=[0., 0., z],
                   lift_m=.13, plane_tolerance_m=.03, segments_ms=times)


def evaluate(sim, seed):
    sim.reset(seed)
    e = sim.episode
    trials = []
    for i in range(5):
        tree = sim.observe()
        if not tree["scene"]["remaining_ms"]:
            break
        # Mechanical probes only. The live agent has to write its own side and action.
        p = tree["scene"]["objects"]
        side = "right" if p["goal"]["position_m"][1] > p["box"]["position_m"][1] else "left"
        raw = f"{side}.hand.sweep(box,goal)"
        r = sim.run(f"test-{i}", tree["snapshot"], raw, syntax=COMPACT)
        trials.append(dict(side=side, ms=r["elapsed_ms"], status=r["status"],
                           code=r.get("error", {}).get("code"), distance=e.distance,
                           box=e.box.tolist(), left=e.left_ticks, right=e.right_ticks))
        if not r["elapsed_ms"]:
            break
    o = e.summary()
    return dict(seed=seed, strict=strict(o), dropped=o["dropped"], eligible=not o["started_in_goal"],
                best=o["best_m"], left=e.left_ticks, right=e.right_ticks, start=o["initial_box_m"],
                goal=o["goal_m"], ticks=e.ticks, trials=trials)


def measure(args):
    from rcl.sim import Humanoid
    robot, spec, seeds = args
    with Humanoid("push", robot, seeds[0], sweep=spec, two_hands=True) as sim:
        rows = [evaluate(sim, seed) for seed in seeds]
    del sim
    gc.collect()
    return dict(spec=spec, rows=rows)


def score(trial, seeds):
    rows = trial["rows"]
    require([r["seed"] for r in rows] == list(seeds), "Incomplete calibration grid")
    for r in rows:
        require(1 <= len(r["trials"]) <= 5 and sum(t["ms"] for t in r["trials"]) == 20*r["ticks"],
                "Invalid calibration clock")
        for t in r["trials"]:
            require(abs(math.dist(t["box"], r["goal"])-t["distance"]) < 1e-10, "Changed geometry")
    data = [r for r in rows if r["eligible"]]
    by_side = {k: [r for r in data if r["trials"][0]["side"] == k] for k in SIDES}
    return dict(n=len(data), strict=sum(r["strict"] for r in data), drops=sum(r["dropped"] for r in data),
                best_mm=round(1000*sum(r["best"] for r in data)/len(data), 2),
                wins={k: sum(r["strict"] for r in group) for k, group in by_side.items()},
                counts={k: len(group) for k, group in by_side.items()},
                touched={k: sum(r[k] > 0 for r in group) for k, group in by_side.items()})


def ranked(records, seeds):
    def rank(i):
        stats = score(records[i], seeds)
        return (stats["drops"], -stats["strict"], -min(stats["wins"].values()), stats["best_mm"], i)
    return sorted(range(len(records)), key=rank)


def refine(best):
    spec = best["spec"]
    # Explore a target offset only after measured contact has left a residual.
    if any(r["eligible"] and not r["strict"] and r["left"]+r["right"] for r in best["rows"]):
        for dx, dy in itertools.product((-.06, -.03, 0., .03, .06), repeat=2):
            if dx or dy:
                yield dict(spec, offset_m=[dx, dy, spec["offset_m"][-1]])


def search(robot, get):
    base = get(robot, "fit", list(initial()), TRAIN)
    top = ranked(base, TRAIN)
    local = get(robot, "refine", list(refine(base[top[0]])), TRAIN)
    variants = base+local
    shortlist = ranked(variants, TRAIN)[:6]
    checks = get(robot, "check", [variants[i]["spec"] for i in shortlist], CHECK)
    winner = ranked(checks, CHECK)[0]
    return dict(robot=robot, fit=base, refine=local, check=checks, shortlist=shortlist, winner=winner,
                selected=checks[winner]["spec"], stats=score(checks[winner], CHECK))


def verify(rows):
    require([r["robot"] for r in rows] == list(ROBOTS), "Wrong robots")
    for data in rows:
        def from_ledger(robot, name, specs, seeds):
            trials = data[name]
            require([trial["spec"] for trial in trials] == specs, "Unexpected search candidates")
            return trials
        require(search(data["robot"], from_ledger) == data, "Selection drift")
    return dict(profiles={d["robot"]: d["selected"] for d in rows}, digest=fingerprint(rows))


def compute(workers):
    with ProcessPoolExecutor(max_workers=workers) as pool:
        def generate(robot, name, specs, seeds):
            runs = []
            for i, result in enumerate(pool.map(measure, [(robot, s, seeds) for s in specs])):
                print(robot, name, i+1, len(specs), score(result, seeds), flush=True)
                runs.append(result)
            return runs
        return [search(r, generate) for r in ROBOTS]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("fit", "audit", "replay"))
    p.add_argument("--archive", type=Path, default=ROOT/"hands-calibration.jsonl.gz")
    p.add_argument("--workers", type=int, default=2)
    args = p.parse_args()
    if args.command == "fit":
        rows = compute(args.workers)
        verify(rows)
        save_rows(args.archive, rows)
    rows = list(read(args.archive))
    report = verify(rows)
    if args.command == "replay":
        require(compute(args.workers) == rows, "Two-hand trajectory drift")
    print(report)


if __name__ == "__main__":
    main()
