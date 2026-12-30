"""Compare original calls, guarded sequences, a concrete menu and a bounded RUA review loop."""

import argparse
import os
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
from pathlib import Path

from ..contact import review
from ..contact.evidence import paired
from ..contact.fetch_improve import save_record
from ..contact.inference import Inference
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import evidence, trials
from .calibration import ROOT
from .tasks import TASKS
from .trials import CONFIRM, DEVELOP

OPTIONS = ("single", "loading", "names", "history", "finish", "vision", "focus", "load")
CONTROLS = dict(base=[], sequence=["sequence"], menu=["menu"])


def test_arms(rules):
    promoted = ["menu", *rules["selected"]]
    return {**CONTROLS, **({"reviewed": promoted} if rules["selected"] else {}), "gray": promoted}


def check(rows, edits, split=DEVELOP, color=True):
    require([(r["task"], r["seed"]) for r in rows] == list(split), "Wrong tabletop split")
    for r in rows:
        evidence.audit(r, r["task"], r["seed"], edits, color)


def reviewer_check(rows, edits):
    check(rows, ["menu", *edits])


def generate(agent, folder, name, split, edits):
    return trials.generate(folder/name, agent, split, edits=edits, color=name != "gray")


def fit(args):
    args.folder.mkdir(parents=True, exist_ok=args.resume)
    with Inference(args.model) as agent:
        def run(name, edits):
            return generate(agent, args.folder, name, DEVELOP, ["menu", *edits])
        # Review the concrete menu first. Longer controls have no role in proposing edits.
        initial = run("menu", [])
        rules = review.select(initial, OPTIONS, review.live(agent, args.folder), run, reviewer_check)
        save_record(args.folder/"ledger.json", rules)
        for name in ("base", "sequence"):
            generate(agent, args.folder, name, DEVELOP, CONTROLS[name])
    print("Selected", rules["selected"])


def load(folder, names, split):
    return {k: [read_json(folder/k/f"{task}-{seed}.json") for task, seed in split] for k in names}


def development(root, folder=None):
    archive = root/"table-development.jsonl.gz"
    if folder is None:
        frozen = read_json(root/"table-policy.json")
        rules = frozen["rules"]
        groups = review.collect(read(archive))
    else:
        rules = read_json(folder/"ledger.json")
        groups = load(folder, [*CONTROLS, *review.methods(rules)], DEVELOP)
    require(list(groups) == [*CONTROLS, *review.methods(rules)], "Missing control or extra candidates")
    for name in ("base", "sequence"):
        check(groups[name], CONTROLS[name])
    review.verify(groups, rules, OPTIONS, reviewer_check)
    review.verify_views(groups)
    expected = dict(rules=rules, arms=test_arms(rules), test=[list(pair) for pair in CONFIRM],
                    dev=review.digest(groups))
    if folder is None:
        require(expected == frozen, "Changed policy, split or discovery traces")
    else:
        save_rows(archive, review.packed(groups))
        save(root/"table-policy.json", expected)
    print("Development", {k: evidence.metrics(v)["strict"] for k, v in groups.items()})
    return expected, groups


def details(rows):
    o = [r["outcome"] for r in rows]
    statuses = Counter(t["receipt"].get("error", {}).get("code", "ok") for r in rows
                       for t in r["turns"] if "receipt" in t)
    return dict(**evidence.metrics(rows), order=sum(t["order"] for t in o),
                finished=sum(t["stages"] == t["required"] for t in o),
                wrong_first=sum(bool(t["lifts"]) and not t["first"] for t in o),
                no_lift=sum(not t["lifts"] for t in o), receipts=dict(statuses))


def compare(groups, old, new):
    gains = paired(groups, old, new, lambda o: o["strict"])
    start = paired(groups, old, new, lambda o: o["first"])
    dropped = paired(groups, old, new, lambda o: o["dropped"])
    def count(score):
        return len(score["gained"])-len(score["lost"])
    by_task = {}
    for task in TASKS:
        part = {k: [r for r in groups[k] if r["task"] == task] for k in (old, new)}
        by_task[task] = paired(part, old, new, lambda o: o["strict"])
    if old == "gray":
        ok = count(start) >= 12 and count(gains) >= 12
    else:
        ok = (count(gains) >= 12 and not dropped["gained"] and all(count(p) >= 0 for p in by_task.values()))
    return dict(**gains, by_task=by_task, first=start, drops=dropped, supported=ok)


def report(groups, frozen):
    arms = test_arms(frozen["rules"])
    require(list(groups) == list(arms), "Missing comparison")
    summary = []
    for name, edits in arms.items():
        rows = groups[name]
        check(rows, edits, CONFIRM, name != "gray")
        for task in (*TASKS, "all"):
            subset = [r for r in rows if task == "all" or r["task"] == task]
            summary.append(dict(method=name, task=task, **details(subset)))
    review.verify_views(groups)
    chosen = "reviewed" if "reviewed" in arms else "menu"
    pairs = [("base", "sequence"), ("sequence", "menu"), ("base", chosen), ("gray", chosen)]
    if chosen == "reviewed":
        pairs.append(("menu", chosen))
    return table(summary), dict(changes=[compare(groups, *pair) for pair in pairs],
                                records=review.digest(groups), policy=fingerprint(frozen))


def replay(job):
    from .camera import camera
    from .world import World
    rows, pixels = job
    world = World()
    with (camera(world) if pixels else nullcontext()) as render:
        for r in rows:
            evidence.audit(r, r["task"], r["seed"], r["edits"], r["color"], world=world, render=render)
    return len(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("fit", "seal", "confirm", "pack", "audit", "replay"))
    p.add_argument("--folder", type=Path, default=Path("runs/table"))
    p.add_argument("--model", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--workers", type=int, default=2)
    p.add_argument("--pixels", action="store_true")
    p.add_argument("--root", type=Path, default=ROOT)
    args = p.parse_args()
    os.environ.setdefault("MUJOCO_GL", "egl")
    root = args.root
    if args.mode == "fit":
        return fit(args)
    frozen, dev = development(root, args.folder if args.mode == "seal" else None)
    if args.mode == "seal":
        return
    arms = frozen["arms"]
    if args.mode == "confirm":
        args.folder.mkdir(parents=True, exist_ok=args.resume)
        with Inference(args.model) as agent:
            for name, edits in arms.items():
                generate(agent, args.folder, name, CONFIRM, edits)
    archive = root/"table.jsonl.gz"
    if args.mode in ("confirm", "pack"):
        groups = load(args.folder, arms, CONFIRM)
        csv, changes = report(groups, frozen)
        save_rows(archive, review.packed(groups))
        save(root/"table.json", changes)
        with (root/"table.csv").open("x") as f:
            f.write(csv)
        print(csv)
        return
    groups = review.collect(read(archive))
    csv, changes = report(groups, frozen)
    require(csv == (root/"table.csv").read_text() and changes == read_json(root/"table.json"), "Report drift")
    print(csv)
    if args.mode == "replay":
        jobs = [(rows[i:i+12], args.pixels) for block in (dev, groups) for rows in block.values()
                for i in range(0, len(rows), 12)]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            print(sum(pool.map(replay, jobs)), "tabletop episodes replayed")


if __name__ == "__main__":
    main()
