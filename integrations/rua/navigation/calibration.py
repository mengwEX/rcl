"""Offline base servo calibration. A fixed RCL route tests motion without a language model."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from rcl.adapter import Adapter
from rcl.compact import COMPACT

from ..contact.evidence import ROOT
from ..report import read, require
from ..rsi import fingerprint, read_json, save, save_rows

SEEDS = tuple(range(11000, 11008))
ROBOTS = ("h1", "h1hand")
ROUTE = ("body.go(j)", "body.go(k)", "body.go(r)", "wait_ms(2000)")


def strict(o):
    return (o["ticks"] == 1000 and o["passed"] is True and o["truncated"] and not o["terminated"]
            and o["reached"] == 4 and not o["wall_ticks"] and o["held_ticks"] >= 50)


def options():
    for gain in (0.50, 0.60, 0.70, 0.80):
        for lateral in (0.04, 0.08, 0.12, 0.16):
            for damp in (0.12, 0.18):
                yield dict(lookahead_m=1., arm_gain=gain, forward_m=0.02, lateral_m=lateral,
                           damping_s=damp, height_m=1.2)


def experiment(env, robot, seed, params):
    from .maze import Driver, Recorder
    record = Recorder(env, robot, seed)
    host = Adapter(Driver(env.unwrapped, robot, "jkr", record.apply, params))
    statuses = []
    for i, action in enumerate(ROUTE):
        tree = host.observe()
        if not tree["scene"]["remaining_ms"]:
            break
        r = host.run(f"test-{i}", tree["snapshot"], action, syntax=COMPACT)
        require(r["status"] != "rejected" and host.last_fault is None, "Driver fault or preflight failure")
        statuses.append(r["status"])
    o = record.outcome()
    del o["samples"]
    return dict(seed=seed, statuses=statuses, outcome=o)


def evaluate(job):
    import gc

    from rcl.sim.backend import maze_environment
    robot, params = job
    with maze_environment(robot) as env:
        rows = [experiment(env, robot, s, params) for s in SEEDS]
    del env
    gc.collect()
    print(robot, params["arm_gain"], params["lateral_m"], params["damping_s"], stats(rows), flush=True)
    return dict(robot=robot, params=params, rows=rows)


def stats(rows):
    require([r["seed"] for r in rows] == list(SEEDS), "Incomplete navigation calibration")
    data = [r["outcome"] for r in rows]
    return dict(strict=sum(bool(strict(o)) for o in data), passed=sum(o["passed"] is True for o in data),
                falls=sum(o["terminated"] for o in data), contacts=sum(o["wall_ticks"] for o in data),
                errors=sum(s != "succeeded" for r in rows for s in r["statuses"]),
                max_final_mm=round(1000*max(o["final_m"] for o in data), 2))


def select(ledger):
    require([(r["robot"], r["params"]) for r in ledger] == [(m, p) for m in ROBOTS for p in options()],
            "Wrong parameter grid")
    chosen = {}
    for robot in ROBOTS:
        scores = [(r["params"], stats(r["rows"])) for r in ledger if r["robot"] == robot]
        winner, score = min(scores, key=lambda p: (p[1]["falls"], -p[1]["strict"], p[1]["contacts"],
                                                    p[1]["errors"], p[1]["max_final_mm"]))
        chosen[robot] = dict(params=winner, score=score)
    return dict(profiles=chosen, ledger=fingerprint(ledger), route=list(ROUTE))


def compute(workers, work=None):
    jobs = [(robot, o) for robot in ROBOTS for o in options()]
    if work is not None:
        work.mkdir(exist_ok=True, parents=True)
        paths = {fingerprint(job): work/(fingerprint(job)+".json") for job in jobs}
        pending = [j for j in jobs if not paths[fingerprint(j)].exists()]
    else:
        pending = jobs
    with ProcessPoolExecutor(max_workers=workers) as pool:
        result = pool.map(evaluate, pending)
        if work is None:
            return list(result)
        for job, item in zip(pending, result):
            path = paths[fingerprint(job)]
            tmp = path.with_suffix(".writing")
            save(tmp, item)
            tmp.rename(path)
    return [read_json(paths[fingerprint(j)]) for j in jobs]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("fit", "audit", "replay"))
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--work", type=Path, help="Keep per-configuration checkpoints during fitting")
    p.add_argument("--archive", type=Path, default=ROOT/"maze-calibration.jsonl.gz")
    args = p.parse_args()
    if args.mode == "fit":
        ledger = compute(args.workers, args.work)
        select(ledger)
        save_rows(args.archive, ledger)
    rows = list(read(args.archive))
    if args.mode == "replay":
        require(rows == compute(args.workers), "Changed physics or results")
    print(select(rows))


if __name__ == "__main__":
    main()
