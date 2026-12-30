"""Paired test of a direction-dependent approach offset on a fixed locomotion policy."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..contact.evidence import ROOT, paired
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import junction
from .calibration import ROBOTS
from .junction_calibration import run, stats

SEEDS = tuple(range(39168, 39200))
ARMS = dict(heading=0., arrival=.18)


def jobs(settings):
    for robot in ROBOTS:
        cal = settings[robot]
        require(cal["accept"], "The heading correction is required")
        for method, g in ARMS.items():
            params = dict(cal["controller"], arrival_m=g)
            for i in range(0, len(SEEDS), 4):
                yield method, (robot, params, cal["offset_mm"], SEEDS[i:i+4])


def compute(settings, workers):
    work = list(jobs(settings))
    records = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for (method, args), rows in zip(work, pool.map(run, (j[1] for j in work))):
            if args[-1][0] == SEEDS[0]:
                records.append(dict(robot=args[0], method=method, rows=[]))
            records[-1]["rows"].extend(rows)
    return records


def evaluate(records, settings):
    require([(v["robot"], v["method"]) for v in records] == [(r, k) for r in ROBOTS for k in ARMS],
            "Changed arrival comparisons")
    sheet, result = [], {}
    for robot in ROBOTS:
        arms, scores = {}, {}
        for v in records:
            if v["robot"] != robot:
                continue
            name, rows = v["method"], v["rows"]
            score = stats(rows, SEEDS)
            groups = []
            for i, seed in enumerate(SEEDS):
                triple = rows[i*3:i*3+3]
                outcomes = [r["outcome"] for r in triple]
                strict = [junction.score(o, j+2)["strict"] for j, o in enumerate(outcomes)]
                groups.append(dict(seed=seed, outcome=dict(all_pass=all(strict), strict=strict,
                    walls=[bool(o["wall_ticks"]) for o in outcomes],
                    falls=[bool(o["terminated"]) for o in outcomes])))
            arms[name] = groups
            score.update(resets=len(groups), all_pass=sum(g["outcome"]["all_pass"] for g in groups),
                         wall_episodes=sum(bool(r["outcome"]["wall_ticks"]) for r in rows))
            scores[name] = score
            sheet.append(dict(robot=robot, method=name, correction_m=ARMS[name], **score))
        change = paired(arms, "heading", "arrival", lambda x: x["all_pass"])
        def added(key):
            return [[a["seed"], junction.EXITS[i]] for a, b in zip(*arms.values())
                    for i, (old, new) in enumerate(zip(a["outcome"][key], b["outcome"][key])) if new and not old]
        old, new = scores.values()
        accept = (new["strict"] >= old["strict"]+10 and new["all_pass"] >= old["all_pass"]+4
                  and not added("walls") and not added("falls") and not change["lost"]
                  and all(new[k] >= old[k] for k in junction.EXITS))
        result[robot] = dict(accept=accept, scores=scores, complete_sets=change,
                             new_wall_contacts=added("walls"), new_falls=added("falls"))
    return table(sheet), dict(arms=ARMS, records=fingerprint(records), heading=fingerprint(settings), results=result)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("compare", "audit", "replay"))
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--workers", type=int, default=3)
    args = p.parse_args()
    settings = read_json(args.root/"heading-calibration.json")["settings"]
    archive, report, sheet = (args.root/("arrival."+ext) for ext in ("jsonl.gz", "json", "csv"))
    if args.mode == "compare":
        save_rows(archive, compute(settings, args.workers))
    records = list(read(archive))
    csv, data = evaluate(records, settings)
    if args.mode == "compare":
        save(report, data)
        with sheet.open("x") as stream:
            stream.write(csv)
    require(read_json(report) == data and sheet.read_text() == csv, "Changed arrival results")
    if args.mode == "replay":
        require(records == compute(settings, args.workers), "Arrival replay changed")
    print(csv)
    print("Accepted", {k: v["accept"] for k, v in data["results"].items()})


if __name__ == "__main__":
    main()
