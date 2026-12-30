"""Fix a single XY offset per robot before the changing-sign operator trials."""

import argparse
import gc
import math
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from rcl.adapter import Adapter
from rcl.compact import COMPACT

from ..contact.evidence import ROOT
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import junction
from .calibration import ROBOTS

OFFSETS = tuple((x, y) for x in (0, 80, 160) for y in (0, 80, 160, 240))
FIT = tuple(range(30000, 30004))
CHECK = tuple(range(30016, 30032))


@dataclass(frozen=True)
class Grid:
    offsets: tuple
    fit: tuple
    check: tuple
    minimum: int


FIXED = Grid(OFFSETS, FIT, CHECK, 3)
HEADING = Grid(tuple((0, y) for y in (0, 240, 280, 300, 320, 360)),
               tuple(range(30048, 30056)), tuple(range(30144, 30160)), 5)


def trial(env, robot, params, offset, seed, exit_id):
    from .junction_sim import Junction, Recorder
    r = Recorder(env, seed)
    host = Adapter(Junction(r, robot, "abcde", params, [x/1000 for x in offset]))
    source = [f"body.go({k})" for k in "ab"+"cde"[exit_id]]+["wait_ms(2000)"]
    status = []
    for i, cmd in enumerate(source):
        tree = host.observe()
        if not tree["scene"]["remaining_ms"]:
            break
        reply = host.run(f"probe-{i}", tree["snapshot"], cmd, syntax=COMPACT)
        require(reply["status"] != "rejected" and not host.last_fault, "Driver or preflight failed")
        status.append(reply["status"])
    return dict(seed=seed, exit=exit_id, status=status, outcome=r.outcome())


def run(job):
    from rcl.sim.backend import maze_environment
    robot, params, offset, seeds = job
    with maze_environment(robot) as env:
        rows = [trial(env, robot, params, offset, s, i) for s in seeds for i in range(3)]
    del env
    gc.collect()
    print(robot, offset, len(rows), flush=True)
    return rows


def stats(rows, seeds):
    require([(r["seed"], r["exit"]) for r in rows] == [(s, i) for s in seeds for i in range(3)],
            "Incomplete mechanical trials")
    counts, walls, falls, error = [0, 0, 0], 0, 0, 0.
    for row in rows:
        out = row["outcome"]
        i = row["exit"]
        require(0 < out["ticks"] <= 1000 and (out["terminated"] or out["truncated"])
                and len(bytes.fromhex(out["trace_sha256"])) == 32 and
                all(s in ("succeeded", "failed", "interrupted") for s in row["status"]), "Unfinished trial")
        counts[i] += junction.score(out, 2+i)["strict"]
        walls += out["wall_ticks"]
        falls += out["terminated"]
        pos = next((s["xy"] for s in out["samples"] if s["tick"] == 900), None)
        error += 1000*math.dist(pos, junction.POINTS[2+i]) if pos else 10000
    return dict(episodes=len(rows), strict=sum(counts), **dict(zip(junction.EXITS, counts)),
                wall_ticks=walls, falls=falls, error_mm=round(error, 3))


def select(rows, grid):
    def rank(r):
        score = stats(r["rows"], grid.fit)
        return (score["falls"], -score["strict"], score["wall_ticks"], score["error_mm"],
                math.hypot(*r["mm"]), r["mm"])
    return min(rows, key=rank)["mm"]


def jobs(params, robot, seedlist, offsets):
    for offset in offsets:
        for i in range(0, len(seedlist), 4):
            yield robot, params[robot], tuple(offset), seedlist[i:i+4]


def compute(params, workers, grid):
    with ProcessPoolExecutor(max_workers=workers) as pool:
        def stage(offsets, seeds, split):
            data = []
            tasks = [j for robot in ROBOTS for j in jobs(params, robot, seeds, offsets[robot])]
            for job, rows in zip(tasks, pool.map(run, tasks)):
                robot, _, offset, batch = job
                if batch[0] == seeds[0]:
                    data.append(dict(robot=robot, split=split, mm=list(offset), rows=[]))
                data[-1]["rows"].extend(rows)
            return data
        fit = stage(dict.fromkeys(ROBOTS, grid.offsets), grid.fit, "fit")
        compare = {r: [(0, 0), select([d for d in fit if d["robot"] == r], grid)] for r in ROBOTS}
        return fit+stage(compare, grid.check, "check")


def report(rows, params, grid):
    expected, decisions, counts = [], {}, []
    for r in ROBOTS:
        expected += [(r, "fit", list(vec)) for vec in grid.offsets]
    for r in ROBOTS:
        best = select([d for d in rows if d["robot"] == r and d["split"] == "fit"], grid)
        expected += [(r, "check", vec) for vec in ([0, 0], best)]
        a, b = (d["rows"] for d in rows if d["robot"] == r and d["split"] == "check")
        old, new = stats(a, grid.check), stats(b, grid.check)
        regressions = sum(any(y["outcome"][k] and not x["outcome"][k] for k in ("terminated", "wall_ticks"))
                          for x, y in zip(a, b))
        ok = (new["strict"] >= old["strict"]+grid.minimum and not regressions and
              all(new[k] >= old[k] for k in junction.EXITS))
        decisions[r] = dict(controller=params[r], offset_mm=best if ok else [0, 0], candidate_mm=best,
                            added_hazards=regressions, accept=ok, original=old, candidate=new)
    require([(d["robot"], d["split"], d["mm"]) for d in rows] == expected, "Changed XY grid")
    for d in rows:
        counts.append(dict(robot=d["robot"], split=d["split"], x_mm=d["mm"][0], y_mm=d["mm"][1],
                           **stats(d["rows"], grid.fit if d["split"] == "fit" else grid.check)))
    return dict(settings=decisions, records=fingerprint(rows)), table(counts)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("fit", "audit", "replay"))
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--heading", action="store_true", help="Scale the correction by the negative X component")
    args = p.parse_args()
    params = read_json(args.root/"route-policy.json")["params"]
    name, grid = "junction-calibration", FIXED
    if args.heading:
        name, grid = "heading-calibration", HEADING
        params = {k: dict(v, negative_x_gain=True) for k, v in params.items()}
    source = args.root/(name+".jsonl.gz")
    ledger = args.root/(name+".json")
    sheet = args.root/(name+".csv")
    if args.mode == "fit":
        save_rows(source, compute(params, args.workers, grid))
    rows = list(read(source))
    policy, csv = report(rows, params, grid)
    if args.mode == "fit":
        save(ledger, policy)
        with sheet.open("x") as out:
            out.write(csv)
    require(policy == read_json(ledger) and csv == sheet.read_text(), "Changed calibration")
    if args.mode == "replay":
        require(rows == compute(params, args.workers, grid), "Junction calibration replay failed")
    print(policy)


if __name__ == "__main__":
    main()
