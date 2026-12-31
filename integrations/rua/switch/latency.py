"""Replay frozen development replies with the stand controller active between decisions."""

import argparse
import math
from itertools import product
from pathlib import Path

from rcl.adapter import Adapter
from rcl.compact import COMPACT

from ..contact.evidence import ROOT
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from ..sim_pool import physics_pool
from . import panel, study, trials
from .signals import APPROACH, EARLIER, HORIZON, TICK

DELAYS = (0, 300, 600, 900, 1200, 1500, 2000, "generation")


def offsets(row, delay):
    return [math.ceil(t["generation"]["seconds"]*1000/TICK) if delay == "generation" else delay//TICK
            for t in row["turns"]]


def jobs(root):
    entry, = [e for e in read(root/"timers-development.jsonl.gz") if e["name"] == "remaining"]
    rows, active = entry["rows"], study.settings(root)
    require([(r["seed"], r["branch"]) for r in rows] == list(product(panel.DEV, panel.CHOICES)),
            "Use every timer development start and both continuations")
    for r in rows:
        trials.audit(r, study.DEV_ROBOT, active, "remaining", "live", r["seed"], r["branch"])
        require(len(r["turns"]) == 3 and r["turns"][2]["generation"]["raw"] == "wait_remaining()" and
                all(t["receipt"]["status"] == "succeeded" for t in r["turns"]), "Unexpected development programs")
    return [(delay, active, rows[i:i+8]) for delay in DELAYS for i in range(0, len(rows), 8)]


def replay(job, *, robot=study.DEV_ROBOT, approach=APPROACH):
    from rcl.sim.backend import door_environment

    from .device import Station
    delay, active, rows = job
    results = []
    settings = active[robot]
    with door_environment(robot) as env:
        for row in rows:
            station = Station(env, robot, row["seed"], settings["pose"], lead=settings["lead"],
                              series=True, monitored=True, clock=True, approach_ms=approach)
            host = Adapter(station)
            executed = 0
            for i, (pause, turn) in enumerate(zip(offsets(row, delay), row["turns"])):
                old = station.ticks
                duration = min(pause, HORIZON-old)*TICK
                if duration:
                    status = station.execute(dict(wait_ms=duration))
                    if status.fault or station.ticks == HORIZON:
                        break
                if any(old*TICK < edge <= station.ticks*TICK for edge in (panel.CHANGE, panel.OFF)):
                    break
                # These are fixed source strings in a new episode, never past request IDs or authorizations.
                now = host.observe()
                source = turn["generation"]["raw"]
                result = host.run(f"delay-{i}", now["snapshot"], source, syntax=COMPACT)
                if result["status"] != "succeeded":
                    break
                executed += 1
            results.append(dict(delay=delay, seed=row["seed"], branch=row["branch"],
                                pause_ticks=offsets(row, delay), executed=executed, trace=station.trace()))
    return results


def onset(job):
    robot, approach, batch = job
    return [dict(robot=robot, approach_ms=approach, **r) for r in replay(batch, robot=robot, approach=approach)]


def early_report(data, work):
    expected = [(robot, ms, row) for robot, ms, (_, _, rows) in work for row in rows]
    require(len(data) == len(expected), "Missing actuator cases")
    groups = {}
    for item, (robot, ms, row) in zip(data, expected):
        require((item["robot"], item["approach_ms"], item["delay"], item["seed"], item["branch"], item["pause_ticks"])
                == (robot, ms, 600, row["seed"], row["branch"], offsets(row, 600)), "Wrong actuator comparison")
        result = panel.outcome(item["seed"], item["branch"], item["trace"])
        groups.setdefault((robot, ms), []).append(result)
    summary = []
    for (robot, ms), rows in groups.items():
        summary.append(dict(robot=robot, approach_ms=ms, n=len(rows),
                            late_second=sum(len(t["starts_ms"]) < 2 or t["starts_ms"][1] >= panel.CHANGE for t in rows),
                            **{k: sum(t[k] for t in rows) for k in
                               ("strict", "timing", "in_window", "stable", "complete")}))
    return table(summary), dict(inputs=fingerprint(work), records=fingerprint(data))


def report(data, work):
    expected = [(delay, row) for delay, _, rows in work for row in rows]
    require(len(data) == len(expected), "Missing latency case")
    summary = []
    by_delay = {k: [] for k in DELAYS}
    for item, (delay, row) in zip(data, expected):
        require((item["delay"], item["seed"], item["branch"], item["pause_ticks"]) ==
                (delay, row["seed"], row["branch"], offsets(row, delay)), "Wrong input trace or delay")
        if delay == 0:
            require(row["trace"] == item["trace"], "No-delay replay changed physics")
        grade = panel.outcome(row["seed"], row["branch"], item["trace"])
        by_delay[delay].append(dict(grade, dispatched_all=item["executed"] == 3))
    for delay, rows in by_delay.items():
        summary.append(dict(delay_ms=delay, n=len(rows), **{k: sum(x[k] for x in rows)
                       for k in ("strict", "timing", "in_window", "stable", "complete", "dispatched_all")}))
    return table(summary), dict(inputs=fingerprint(work), records=fingerprint(data))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("collect", "audit", "replay"))
    p.add_argument("--workers", type=int, default=2)
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--earlier", action="store_true", help="Pair two approach times at a fixed 600 ms charge")
    args = p.parse_args()
    work = jobs(args.root)
    label, run, evaluate = "latency", replay, report
    if args.earlier:
        work = [(r, ms, j) for r in study.POSES for ms in (APPROACH, EARLIER) for j in work if j[0] == 600]
        label, run, evaluate = "onset", onset, early_report
    archive, ledger, sheet = (args.root/(label+"."+s) for s in ("jsonl.gz", "json", "csv"))
    if args.mode != "audit":
        with physics_pool(args.workers) as pool:
            fresh = [v for batch in pool.imap(run, work) for v in batch]
    if args.mode == "collect":
        csv, report_data = evaluate(fresh, work)
        save_rows(archive, fresh)
        save(ledger, report_data)
        with sheet.open("x") as stream:
            stream.write(csv)
    data = list(read(archive))
    if args.mode != "audit":
        require(fresh == data, "Physical replay differed")
    csv, report_data = evaluate(data, work)
    require(sheet.read_text() == csv and read_json(ledger) == report_data, "Latency report changed")
    print(csv)


if __name__ == "__main__":
    main()
