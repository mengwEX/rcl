"""Archive real Fetch episodes, freeze a policy, then confirm on new paired scenes."""

import argparse
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import fetch_calibration, fetch_improve
from .evidence import ROOT, paired
from .fetch_evidence import audit_row, metrics, replay_chunk
from .fetch_improve import DEVELOP, TASKS
from .inference import Inference

TEST = [(task, 10000+i*100+j) for i, task in enumerate(TASKS) for j in range(64)]


def methods(frozen):
    return ("plain", "card", "timed", "contact") + (("learned",) if frozen["rules"]["selected"] else ())


def selected(frozen, guide):
    if guide.startswith("trial"):
        return frozen["rules"]["rounds"][int(guide[5:])-1]["edits"]
    return frozen["rules"]["selected"] if guide == "learned" else []


def load(folder, method, split):
    return [read_json(folder/f"{seed}-{method}.json") for task, seed in split]


def verify(rows, method, split, fit, edits, control):
    require([(r["task"], r["seed"]) for r in rows] == split, "Missing or disordered seeds")
    for r, old in zip(rows, control):
        audit_row(r, r["task"], method, fit, edits)
        a, b = r["turns"][0], old["turns"][0]
        require(a["tree"]["scene"] == b["tree"]["scene"] and a["rgb"] == b["rgb"]
                and r["instruction"] == old["instruction"], "Initial scene, image or instruction changed")


def calibration(root):
    return fetch_calibration.choose(list(read(root/"fetch-calibration.jsonl.gz")))


def baseline(args):
    rows = load(args.folder, "plain", DEVELOP)
    verify(rows, "plain", DEVELOP, {}, [], rows)
    save_rows(args.root/"fetch-baseline.jsonl.gz", rows)
    save(args.root/"fetch-diagnostics.json", fetch_improve.diagnose(rows))


def controls(root):
    rows = list(read(root/"fetch-baseline.jsonl.gz"))
    verify(rows, "plain", DEVELOP, {}, [], rows)
    require(read_json(root/"fetch-diagnostics.json") == fetch_improve.diagnose(rows), "Changed diagnosis")
    return rows


def seal(args):
    root = args.root
    rules = read_json(args.folder/"ledger.json")
    names = ["card", "contact"]+[f"trial{i+1}" for i in range(len(rules["rounds"]))]
    data = {m: load(args.folder, m, DEVELOP) for m in names}
    frozen = dict(calibration=calibration(root), rules=rules, dev=fingerprint(data),
                  controls=fingerprint(controls(root)), test=TEST)
    for m, rows in data.items():
        verify(rows, m, DEVELOP, frozen["calibration"], selected(frozen, m), controls(root))
    require(fetch_improve.learn(data["contact"], lambda i, e: data[f"trial{i}"]) == rules,
            "Selection mismatch")
    save_rows(root/"fetch-development.jsonl.gz", [r for rows in data.values() for r in rows])
    save(root/"fetch-policy.json", frozen)


def development(root):
    frozen = read_json(root/"fetch-policy.json")
    base = controls(root)
    require(frozen["controls"] == fingerprint(base) and frozen["calibration"] == calibration(root)
            and frozen["test"] == [list(x) for x in TEST], "Changed inputs or split")
    data = {}
    for r in read(root/"fetch-development.jsonl.gz"):
        data.setdefault(r["guide"], []).append(r)
    require(fingerprint(data) == frozen["dev"], "Development changed")
    for m, rows in data.items():
        verify(rows, m, DEVELOP, frozen["calibration"], selected(frozen, m), base)
    require(fetch_improve.learn(data["contact"], lambda i, e: data[f"trial{i}"]) == frozen["rules"],
            "Wrong improvement decisions")
    return frozen, dict(plain=base, **data)


def report(data, frozen):
    names = methods(frozen)
    require(list(data) == list(names), "Unexpected methods")
    for guide, rows in data.items():
        verify(rows, guide, TEST, frozen["calibration"], selected(frozen, guide), data["plain"])
    scores, changes = [], {}
    for task in TASKS:
        group = {m: [r for r in data[m] if r["task"] == task] for m in names}
        by_method = {m: metrics(rows) for m, rows in group.items()}
        for name, stats in by_method.items():
            flat = {k: v for k, v in stats.items() if not isinstance(v, dict)}
            scores.append(dict(task=task, method=name, **flat))
        options = []
        for lhs, rhs in zip(names, names[1:]):
            change = paired(group, lhs, rhs, lambda o: o["strict"])
            a, b = by_method[lhs], by_method[rhs]
            delta = b["strict"]-a["strict"]
            if rhs == "learned":
                gain = delta >= 3 or b["output_tokens"]*100 <= 95*a["output_tokens"]
                cost = b["input_tokens"]*100 <= (175 if delta > 0 else 110)*a["input_tokens"]
                ok = gain and cost and not change["lost"]
            elif rhs == "contact":
                ok = delta >= 10 and len(change["lost"]) <= a["strict"]//5
            else:
                ok = delta >= 3 and not change["lost"]
            before = {r["seed"] for r in group[lhs] if r["outcome"]["dropped"]}
            after = {r["seed"] for r in group[rhs] if r["outcome"]["dropped"]}
            options.append(dict(**change, new_drops=sorted(after-before), supported=ok and not (after-before)))
        changes[task] = dict(scores=by_method, paired=options)
    return table(scores), dict(results=changes, records=fingerprint(data), policy=fingerprint(frozen))


def confirm(args, frozen):
    args.folder.mkdir(parents=True, exist_ok=args.resume)
    with Inference(args.model) as agent:
        for method in methods(frozen):
            fetch_improve.generate(agent, args.folder, method, TEST, frozen["calibration"], selected(frozen, method))


def replay(data, dev, frozen, workers, pixels):
    chunks = []
    for dataset in (dev, data):
        for method, rows in dataset.items():
            for task in TASKS:
                group = [r for r in rows if r["task"] == task]
                for start in range(0, len(group), 16):
                    chunks.append((task, method, frozen["calibration"], selected(frozen, method),
                                   group[start:start+16], pixels))
    with ProcessPoolExecutor(max_workers=workers) as pool:
        print(sum(pool.map(replay_chunk, chunks)), "Fetch episodes replayed")


def main(args):
    root = args.root
    if args.mode == "baseline":
        return baseline(args)
    if args.mode == "controls":
        rows = controls(root)
        print(fetch_improve.diagnose(rows))
        return
    if args.mode == "seal":
        seal(args)
    frozen, dev = development(root)
    print("Verified development episodes and selection")
    if args.mode == "seal":
        return
    if args.mode == "confirm":
        confirm(args, frozen)
    if args.mode in ("pack", "confirm"):
        data = {m: load(args.folder, m, TEST) for m in methods(frozen)}
        csv, ledger = report(data, frozen)
        save_rows(root/"fetch.jsonl.gz", [r for rows in data.values() for r in rows])
        save(root/"fetch.json", ledger)
        with (root/"fetch.csv").open("x") as f:
            f.write(csv)
        print(csv)
        return
    data = {}
    for row in read(root/"fetch.jsonl.gz"):
        data.setdefault(row["guide"], []).append(row)
    csv, ledger = report(data, frozen)
    require(csv == (root/"fetch.csv").read_text() and ledger == read_json(root/"fetch.json"), "Report drift")
    print(csv)
    if args.mode == "replay":
        replay(data, dev, frozen, args.workers, args.pixels)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("baseline", "controls", "seal", "confirm", "pack", "audit", "replay"))
    p.add_argument("--folder", type=Path, default=Path("runs/fetch"))
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--model", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--pixels", action="store_true")
    os.environ.setdefault("MUJOCO_GL", "egl")
    main(p.parse_args())
