"""H1 only. Adjust arm reach and lean after short losses of head height on development."""

import argparse
import gc
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path

from ..contact.evidence import ROOT, paired
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from .calibration import POSES, stats, trial

FIT = tuple(range(40320, 40336))
CHECK = tuple(range(40384, 40416))
GRID = [[lean, 1.57, 0., x, .265, z] for lean, x, z in
        product((.025, .0375, .05), (.665, .69, .71), (1.11, 1.135))]
BASE = POSES["h1"]


def batch(job):
    from rcl.sim.backend import door_environment
    pose, seeds = job
    with door_environment("h1") as env:
        rows = [trial(env, "h1", None, s, pose) for s in seeds]
    del env
    gc.collect()
    print(pose, seeds[0], flush=True)
    return rows


def select(entries):
    def rank(entry):
        _, v = stats(entry["rows"], FIT)
        return (v["unstable"], -v["strict"], -v["contact"], -v["timing"], v["total_error_ms"],
                entry["pose"])
    return min(entries, key=rank)["pose"]


def compute(workers):
    with ProcessPoolExecutor(max_workers=workers) as pool:
        def stage(split, poses, seeds):
            jobs = [(p, seeds[i:i+4]) for p in poses for i in range(0, len(seeds), 4)]
            entries = []
            for (pose, cases), rows in zip(jobs, pool.map(batch, jobs)):
                if cases[0] == seeds[0]:
                    entries.append(dict(split=split, pose=pose, rows=[]))
                entries[-1]["rows"].extend(rows)
            return entries
        fit = stage("fit", GRID, FIT)
        return fit+stage("check", (BASE, select(fit)), CHECK)


def evaluate(entries):
    candidate = select(entries[:len(GRID)])
    expected = [("fit", p) for p in GRID]+[("check", p) for p in (BASE, candidate)]
    require([(e["split"], e["pose"]) for e in entries] == expected, "Changed posture grid")
    arms, scores, rows = {}, {}, []
    for entry in entries:
        pose, split = entry["pose"], entry["split"]
        episodes, totals = stats(entry["rows"], FIT if split == "fit" else CHECK)
        if split == "check":
            name = "original" if not arms else "adjusted"
            arms[name], scores[name] = episodes, totals
        rows.append(dict(split=split, lean=pose[0], x=pose[3], z=pose[5], **totals))
    strict = paired(arms, "original", "adjusted", lambda o: o["strict"])
    stable = paired(arms, "original", "adjusted", lambda o: o["stable"])
    old, new = scores.values()
    accept = (new["strict"] >= old["strict"]+4 and not stable["lost"] and
              new["timing"] >= old["timing"] and new["contact"] >= old["contact"]
              and new["receipt"] >= old["receipt"])
    return table(rows), dict(records=fingerprint(entries), candidate=candidate, accept=accept,
                             pose=candidate if accept else BASE, strict=strict, stable=stable, scores=scores)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("fit", "audit", "replay"))
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--root", type=Path, default=ROOT)
    args = p.parse_args()
    archive, ledger, sheet = (args.root/("posture."+ext) for ext in ("jsonl.gz", "json", "csv"))
    if args.mode == "fit":
        save_rows(archive, compute(args.workers))
    entries = list(read(archive))
    csv, data = evaluate(entries)
    if args.mode == "fit":
        save(ledger, data)
        with sheet.open("x") as stream:
            stream.write(csv)
    require(read_json(ledger) == data and sheet.read_text() == csv, "Posture evidence changed")
    if args.mode == "replay":
        require(compute(args.workers) == entries, "Posture replay changed")
    print(csv, data["accept"], data["pose"])


if __name__ == "__main__":
    main()
