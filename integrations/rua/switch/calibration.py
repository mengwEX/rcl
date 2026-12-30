"""Separate the switch servo comparison from RGB interpretation and program generation."""

import argparse
import gc
import math
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path

from rcl.adapter import Adapter
from rcl.compact import COMPACT

from ..contact.evidence import ROOT, paired
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from .signals import HOLDS, HORIZON, score

POSES = {"h1": [.05, 1.57, 0., .71, .265, 1.11], "h1hand": [.025, 1.57, .78, .50, .315, 1.11]}
LEADS = (None, 5, 7, 9)
FIT = tuple(range(40192, 40208))
CHECK = tuple(range(40256, 40288))
CODES = tuple(product(HOLDS, repeat=4))


def holds(seed):
    return CODES[seed % len(CODES)]


def trial(env, robot, lead, seed, pose=None):
    from .device import Station
    station = Station(env, robot, seed, POSES[robot] if pose is None else pose, lead=lead)
    host = Adapter(station)
    commands = [f"left.hand.press_ms(lever,{v})" for v in holds(seed)]
    status, measured = [], []
    while (tree := host.observe())["scene"]["remaining_ms"]:
        cmd = commands.pop(0) if commands else f'wait_ms({min(10000, tree["scene"]["remaining_ms"])})'
        result = host.run(f"probe-{len(status)}", tree["snapshot"], cmd, syntax=COMPACT)
        status.append(result["status"])
        require(not host.last_fault and result["status"] != "rejected", "Unexpected servo error")
        measured.extend(r["actual"] for r in result["reports"])
    return dict(seed=seed, status=status, measured=measured, trace=station.trace())


def batch(job):
    from rcl.sim.backend import door_environment
    robot, lead, seeds = job
    with door_environment(robot) as env:
        rows = [trial(env, robot, lead, s) for s in seeds]
    del env
    gc.collect()
    print(robot, lead, seeds[0], flush=True)
    return rows


def checked(trace, goals):
    require(0 <= trace["ticks"] <= HORIZON and len(bytes.fromhex(trace["sha256"])) == 32
            and all(type(v) is bool for v in trace["hand_contact"])
            and all(math.isfinite(v) for v in trace["lever_rad"])
            and all(math.isfinite(trace[k]) for k in ("head_min_m", "door_max_rad", "door_return")),
            "Invalid switch trace")
    return score(trace, goals)


def stats(rows, seeds):
    require([v["seed"] for v in rows] == list(seeds), "Missing switch records")
    scenarios, error = [], 0
    for v in rows:
        goals = holds(v["seed"])
        o = checked(v["trace"], goals)
        require(v["trace"]["terminated"] or v["trace"]["truncated"], "Unfinished mechanical trial")
        require(1 <= len(v["status"]) <= 6 and all(s in ("succeeded", "failed", "interrupted") for s in v["status"]),
                "Invalid servo response")
        durations = o["measured_ms"]
        error += sum(abs(a-b) for a, b in zip(durations, goals))+2000*abs(len(durations)-len(goals))
        scenarios.append(dict(seed=v["seed"], outcome=o))
    outcomes = [s["outcome"] for s in scenarios]
    return scenarios, dict(episodes=len(rows), strict=sum(o["strict"] for o in outcomes),
                           unstable=sum(not o["stable"] for o in outcomes),
                           timing=sum(o["timing"] for o in outcomes),
                           contact=sum(len(o["touched"]) == 4 and all(o["touched"]) for o in outcomes),
                           receipt=sum(v["status"] == ["succeeded"]*len(v["status"]) for v in rows),
                           total_error_ms=error)


def choose(entries):
    def rank(entry):
        _, v = stats(entry["rows"], FIT)
        return v["unstable"], -v["strict"], -v["timing"], v["total_error_ms"], entry["lead"]
    return min((e for e in entries if e["lead"] is not None), key=rank)["lead"]


def compute(workers):
    with ProcessPoolExecutor(max_workers=workers) as pool:
        def run(split, leads, seeds):
            jobs = [(r, k, seeds[i:i+4]) for r in POSES for k in leads[r] for i in range(0, len(seeds), 4)]
            entries = []
            for (robot, lead, cases), rows in zip(jobs, pool.map(batch, jobs)):
                if cases[0] == seeds[0]:
                    entries.append(dict(robot=robot, split=split, lead=lead, rows=[]))
                entries[-1]["rows"].extend(rows)
            return entries
        fit = run("fit", dict.fromkeys(POSES, LEADS), FIT)
        selected = {r: (None, choose([e for e in fit if e["robot"] == r])) for r in POSES}
        return fit+run("check", selected, CHECK)


def evaluate(entries):
    expected = [(r, "fit", l) for r in POSES for l in LEADS]
    settings, summary = {}, []
    for r, pose in POSES.items():
        selected = choose([e for e in entries if e["robot"] == r and e["split"] == "fit"])
        expected += [(r, "check", l) for l in (None, selected)]
        arms, scores = {}, {}
        for e in entries:
            if e["robot"] != r:
                continue
            split, lead = e["split"], e["lead"]
            rows, totals = stats(e["rows"], FIT if split == "fit" else CHECK)
            summary.append(dict(robot=r, split=split, lead=lead if lead is not None else "fixed", **totals))
            if split == "check":
                name = "fixed" if lead is None else "feedback"
                arms[name], scores[name] = rows, totals
        strict = paired(arms, "fixed", "feedback", lambda v: v["strict"])
        stable = paired(arms, "fixed", "feedback", lambda v: v["stable"])
        old, new = scores.values()
        accept = (new["strict"] >= old["strict"]+3 and new["timing"] >= old["timing"]
                  and new["contact"] >= old["contact"] and not stable["lost"])
        settings[r] = dict(pose=pose, lead=selected if accept else None, candidate=selected,
                           accept=accept, strict=strict, stable=stable, scores=scores)
    require([(e["robot"], e["split"], e["lead"]) for e in entries] == expected, "Changed servo comparisons")
    return table(summary), dict(settings=settings, records=fingerprint(entries))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("fit", "audit", "replay"))
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--root", type=Path, default=ROOT)
    args = p.parse_args()
    archive, ledger, sheet = (args.root/("servo."+ext) for ext in ("jsonl.gz", "json", "csv"))
    if args.mode == "fit":
        save_rows(archive, compute(args.workers))
    entries = list(read(archive))
    csv, data = evaluate(entries)
    if args.mode == "fit":
        save(ledger, data)
        with sheet.open("x") as stream:
            stream.write(csv)
    require(read_json(ledger) == data and sheet.read_text() == csv, "Servo evidence changed")
    if args.mode == "replay":
        require(compute(args.workers) == entries, "Servo replay changed")
    print(csv, {k: v["lead"] for k, v in data["settings"].items()})


if __name__ == "__main__":
    main()
