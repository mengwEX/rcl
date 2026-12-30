"""Reproducible device-only calibration for stock Fetch. Never invoked by the live operator."""

import argparse
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.language import compile_rcl

from ..report import read, require
from ..rsi import fingerprint, save_rows
from .evidence import ROOT
from .fetch_trials import outcome

SEEDS = tuple(range(9700, 9732))
DEFAULTS = dict(curl=120, move=240, reach=560)
PICK = ("tool.gripper.curl_pct(0)\ntool.approach(block)\ntool.gripper.clamp()\n"
        "tool.move_mm(up,100)\ntool.reach(goal)")
SWEEP = "tool.sweep(block,goal)"
ENV = {}


def profile(task, spec):
    if task == "pick":
        return dict(gripper=True, approach=spec, clamp=True, defaults=DEFAULTS)
    return dict(gripper=False, sweep=spec, defaults=DEFAULTS)


def spec(a, b, duration, z=0):
    return dict(approach_m=a, stop_m=b, lift_m=0.10, offset_m=[0, 0, z],
                plane_tolerance_m=0.012, segments_ms=[160, 360, 160, duration])


def trials():
    for height in (0.07, 0.10, 0.12):
        for times in ((360, 200), (400, 240), (440, 240)):
            yield "pick", dict(clearance_m=height, segments_ms=list(times)), None
    for task in ("push", "slide"):
        times = (480, 640, 800, 1000) if task == "push" else (640, 760, 880, 1000, 1120, 1240, 1320)
        for a, b in ((.08, .05), (.09, .05), (.10, .04), (.12, .06), (.08, .065)):
            for t in times:
                yield task, spec(a, b, t), None
    # Exploratory only. Shorter strokes do not add a call to the language.
    for a, b, z in ((.08, .065, 0), (.12, .06, 0), (.09, .05, 0), (.08, .065, .01)):
        for travel in (.25, .4, .5, .6, .7, .8, .9):
            for gain in (.70, .85, 1., 1.15, 1.3):
                yield "slide", spec(a, b, round(1000*travel*gain/40)*40, z), travel


def shorter(source, tree, spec, fraction):
    """Build an experimental Core path with a shorter follow-through on the table."""
    points = tree["scene"]["objects"]
    a, b = (points[k]["position_m"] for k in ("block", "goal"))
    distance = math.dist(a[:2], b[:2])
    factor = fraction - spec["stop_m"]/distance
    xyz = [p+(q-p)*factor for p, q in zip(a[:2], b[:2])]+[a[2]+spec["offset_m"][2]]
    fields = [f"{v*1000:.6f}mm" for v in xyz]
    core = source.rsplit("to(", 1)[0]+"to("+",".join(fields)+f',{spec["segments_ms"][-1]}ms))'
    require(compile_rcl(core)["steps"][0]["do"][0]["op"] == "path", "Expected a single path")
    return core


def evaluate(args):
    from .fetch import Driver, Recorder, environment
    task, calibration, fraction = args
    if task not in ENV:
        ENV[task] = environment(task)
    rows = []
    for seed in SEEDS:
        log = Recorder(ENV[task], seed)
        driver = Driver(log.start, log.step, **profile(task, calibration))
        host = Adapter(driver)
        tree = host.observe()
        token = tree["snapshot"]
        high = log.start["desired_goal"][2] > log.start["achieved_goal"][2]+0.005
        source = PICK+("" if high else "\ntool.gripper.curl_pct(0)") if task == "pick" else SWEEP
        syntax = COMPACT
        if fraction is not None:
            checked = host.check(token, source, syntax=COMPACT)
            if "canonical" in checked:
                source, syntax = shorter(checked["canonical"], tree, calibration, fraction), "rcl"
        r = host.run("calibrate", token, source, syntax=syntax)
        require(host.last_fault is None, "Unexpected driver fault")
        trace = log.finish(driver)
        rows.append(dict(seed=seed, status=r["status"], code=r.get("error", {}).get("code"),
                         source=fingerprint(source), trace=fingerprint(trace), outcome=outcome(task, trace)))
    return dict(task=task, spec=calibration, fraction=fraction, rows=rows, stats=stats(rows))


def stats(rows):
    require([r["seed"] for r in rows] == list(SEEDS), "Missing calibration seeds")
    useful = [r for r in rows if r["outcome"]["initial_m"] >= 0.05]
    return dict(n=len(useful), strict=sum(r["outcome"]["strict"] for r in useful),
                dropped=sum(r["outcome"]["dropped"] for r in useful),
                touched=sum(r["outcome"]["touched"] for r in useful),
                reached=sum(r["status"] == "succeeded" for r in useful),
                mean_final_mm=round(1000*sum(r["outcome"]["final_m"] for r in useful)/len(useful), 3))


def choose(data):
    grid = list(trials())
    require([(r["task"], r["spec"], r["fraction"]) for r in data] == grid, "Calibration grid changed")
    require(all(r["stats"] == stats(r["rows"]) for r in data), "Calibration totals differ")
    report = {}
    for group in ("pick", "push", "slide", "shorter"):
        options = [x for x in data if (x["task"] if x["fraction"] is None else "shorter") == group]
        feasible = [x for x in options if x["stats"]["dropped"] == 0]
        winner = min(feasible, key=lambda x: (-x["stats"]["strict"], x["stats"]["mean_final_mm"]))
        report[group] = dict(variants=len(options), **{k: winner[k] for k in ("spec", "fraction", "stats")})
    return dict(ledger=fingerprint(data), seeds=list(SEEDS), results=report,
                profiles={k: profile(k, report[k]["spec"]) for k in ("pick", "push", "slide")})


def compute(workers):
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(evaluate, trials()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["fit", "audit", "replay"])
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--archive", type=Path, default=ROOT/"fetch-calibration.jsonl.gz")
    args = parser.parse_args()
    if args.command == "fit":
        rows = compute(args.workers)
        choose(rows)
        save_rows(args.archive, rows)
    data = list(read(args.archive))
    if args.command == "replay":
        require(data == compute(args.workers), "Calibration physics drift")
    for name, item in choose(data)["results"].items():
        print(name, item)


if __name__ == "__main__":
    main()
