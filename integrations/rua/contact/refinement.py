"""Evaluate count-only review against the original and manually shortened menus."""

import argparse
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from ..tabletop import study as bench
from . import interaction, refine, review
from .evidence import ROOT
from .fetch_evidence import metrics
from .fetch_improve import TASKS, save_record
from .inference import Inference

STOCK = tuple((t, 23100+i*40+j, lang)
              for i, t in enumerate(TASKS) for j in range(24) for lang in interaction.LANGUAGES)
TABLE = tuple((task, 23680+32*i+j) for i, task in enumerate(bench.TASKS) for j in range(32))


def arms(selected, tabletop):
    variants = {"menu": [], "shortlist": ["shortlist"]}
    if selected not in variants.values():
        variants["reviewed"] = selected
    chosen = next(k for k, edits in variants.items() if edits == selected)
    if tabletop:
        variants["gray"] = selected
    return variants, chosen


class Block:
    """Each reviewer is scoped to one device interface with its own development split."""

    def __init__(self, key, baseline, calibration):
        self.key = key
        self.table = key == "table"
        self.fit = calibration
        self.dev = bench.DEVELOP if self.table else tuple(s for s in interaction.DEVELOP if s[0] == key)
        self.test = TABLE if self.table else tuple(s for s in STOCK if s[0] == key)
        self.initial = [r for r in baseline if self.table or r["task"] == key]

    def check(self, rows, edits, name=None):
        split = self.dev if name is None else self.test
        if self.table:
            bench.check(rows, ["menu", *edits], split, name != "gray")
        else:
            interaction.check(rows, "menu", edits, split, self.fit)

    def generate(self, agent, directory, name, edits, split):
        folder = directory/self.key
        folder.mkdir(parents=True, exist_ok=True)
        if self.table:
            return bench.generate(agent, folder, name, split, ["menu", *edits])
        return interaction.generate(agent, folder, name, "menu", edits, split, self.fit)

    def load(self, folder, names, split):
        source = bench if self.table else interaction
        return source.load(folder/self.key, names, split)

    def train(self, agent, folder):
        def run(name, edits):
            return self.generate(agent, folder, name, edits, self.dev)
        ledger = refine.select(self.initial, refine.live(agent, folder/self.key), run, self.check)
        save_record(folder/self.key/"ledger.json", ledger)
        print(self.key, "selected", ledger["selected"])

    def policy(self, trials, rules):
        refine.verify(self.initial, trials, rules, self.check)
        variants, selected = arms(rules["selected"], self.table)
        return dict(rules=rules, arms=variants, chosen=selected, test=[list(s) for s in self.test],
                    baseline=review.digest(dict(menu=self.initial)), dev=review.digest(trials))

    def report(self, rows, policy):
        require(list(rows) == list(policy["arms"]), "Missing confirmation or extra arm")
        for name, edits in policy["arms"].items():
            self.check(rows[name], edits, name)
        review.verify_views(rows)
        candidates = [k for k in rows if k not in ("menu", "gray")]
        lines, changes = [], {}
        if self.table:
            for name, batch in rows.items():
                for task in (*bench.TASKS, "all"):
                    group = [r for r in batch if task == "all" or r["task"] == task]
                    lines.append(dict(method=name, task=task, **bench.details(group)))
            changes["menu"] = [bench.compare(rows, "menu", k) for k in candidates]
            changes["camera"] = bench.compare(rows, "gray", policy["chosen"])
        else:
            for lang in interaction.LANGUAGES:
                group = {k: [r for r in batch if r["language"] == lang] for k, batch in rows.items()}
                for name, batch in group.items():
                    lines.append(dict(task=self.key, language=lang, method=name, **metrics(batch)))
                changes[lang] = []
                for k in candidates:
                    pair = interaction.compare(group, "menu", k)
                    pair["supported"] = pair["supported"] and review.compare(group["menu"], group[k])["accept"]
                    changes[lang].append(pair)
        return lines, dict(records=review.digest(rows), comparisons=changes, chosen=policy["chosen"])

    def jobs(self, dev, test, policy, pixels):
        proposals = {r["method"]: r["edits"] for r in policy["rules"]["rounds"] if "method" in r}
        for groups, choices in ((dev, proposals), (test, policy["arms"])):
            for name, rows in groups.items():
                for i in range(0, len(rows), 12):
                    batch = rows[i:i+12]
                    if self.table:
                        yield batch, pixels
                    else:
                        yield self.key, batch, self.fit, "menu", choices[name], pixels


def pack(groups):
    for block, data in groups.items():
        for rec in review.packed(data):
            yield dict(block=block, **rec)


def unpack(path, blocks):
    records = {k: {} for k in blocks}
    for entry in read(path):
        key = entry["block"]
        require(key in blocks, "Wrong review block")
        records[key].setdefault(entry["method"], []).append(entry["row"])
    return records


def setup(root, tabletop):
    source = "table" if tabletop else "interaction"
    reference = read_json(root/f"{source}-policy.json")
    original = review.collect(read(root/f"{source}-development.jsonl.gz"))
    require(review.digest(original) == reference["dev"], "Changed development data")
    return {k: Block(k, original["menu"], reference.get("calibration"))
            for k in (("table",) if tabletop else TASKS)}


def development(blocks, root, stem, folder=None):
    archive = root/f"{stem}-development.jsonl.gz"
    policy = root/f"{stem}-policy.json"
    if folder is None:
        frozen = read_json(policy)
        rules = {k: frozen[k]["rules"] for k in blocks}
        groups = unpack(archive, blocks)
    else:
        rules = {k: read_json(folder/k/"ledger.json") for k in blocks}
        groups = {k: b.load(folder, review.methods(rules[k]), b.dev) for k, b in blocks.items()}
    expected = {k: b.policy(groups[k], rules[k]) for k, b in blocks.items()}
    if folder is None:
        require(expected == frozen, "Selections or splits changed")
    else:
        save_rows(archive, pack(groups))
        save(policy, expected)
    for k, p in expected.items():
        print(k, p["chosen"], p["rules"]["selected"], len(p["rules"]["initial"]["wins"]), "->",
              len(p["rules"]["final"]["wins"]), "strict")
    return expected, groups


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("fit", "seal", "confirm", "pack", "audit", "replay"))
    p.add_argument("--folder", type=Path, default=Path("runs/refine"))
    p.add_argument("--table", action="store_true")
    p.add_argument("--model", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--workers", type=int, default=2)
    p.add_argument("--pixels", action="store_true")
    p.add_argument("--root", type=Path)
    args = p.parse_args()
    os.environ.setdefault("MUJOCO_GL", "egl")
    root = args.root or (bench.ROOT if args.table else ROOT)
    stem = "workbench" if args.table else "refined"
    blocks = setup(root, args.table)
    if args.mode == "fit":
        args.folder.mkdir(parents=True, exist_ok=args.resume)
        with Inference(args.model) as agent:
            for b in blocks.values():
                b.train(agent, args.folder)
        return
    policy, dev = development(blocks, root, stem, args.folder if args.mode == "seal" else None)
    if args.mode == "seal":
        return
    if args.mode == "confirm":
        args.folder.mkdir(parents=True, exist_ok=args.resume)
        with Inference(args.model) as agent:
            for k, b in blocks.items():
                for name, edits in policy[k]["arms"].items():
                    b.generate(agent, args.folder, name, edits, b.test)
    archive = root/f"{stem}.jsonl.gz"
    writing = args.mode in ("confirm", "pack")
    if writing:
        test = {k: b.load(args.folder, policy[k]["arms"], b.test) for k, b in blocks.items()}
    else:
        test = unpack(archive, blocks)
    lines, results = [], {}
    for k, b in blocks.items():
        rows, results[k] = b.report(test[k], policy[k])
        lines.extend(rows)
    report = dict(results=results, policy=fingerprint(policy))
    csv = table(lines)
    if writing:
        save_rows(archive, pack(test))
        save(root/f"{stem}.json", report)
        with (root/f"{stem}.csv").open("x") as stream:
            stream.write(csv)
    else:
        require(csv == (root/f"{stem}.csv").read_text() and report == read_json(root/f"{stem}.json"),
                "Review report drift")
    print(csv)
    if args.mode == "replay":
        jobs = [job for k, b in blocks.items() for job in b.jobs(dev[k], test[k], policy[k], args.pixels)]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            print(sum(pool.map(bench.replay if args.table else interaction.replay, jobs)), "new trials replayed")


if __name__ == "__main__":
    main()
