"""Paired-language Fetch extension with a preflight diagnostic and a development-only reviewer."""

import argparse
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from rcl.compact import COMPACT
from rcl.session import Session

from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import fetch_study, fetch_trials, review
from .evidence import ROOT, paired
from .fetch_evidence import audit_row, metrics
from .fetch_improve import TASKS, save_record, settings
from .fetch_limits import preflight
from .inference import Inference

LANGUAGES = ("en", "zh")
DEVELOP = tuple((t, 16000+i*32+j, lang) for i, t in enumerate(TASKS) for j in range(8) for lang in LANGUAGES)
CONFIRM = tuple((t, 16100+i*40+j, lang) for i, t in enumerate(TASKS) for j in range(32) for lang in LANGUAGES)
OPTIONS = ("held", "single", "loading", "contact", "names", "history", "finish", "focus", "load")


def diagnostic(data):
    """Compare unchanged rejected source with only the opt-in identifier flag enabled."""
    result = {}
    for name, rows in data.items():
        result[name] = {}
        for task in TASKS:
            rejected, valid = 0, []
            for row in rows:
                if row["task"] != task:
                    continue
                for i, t in enumerate(row["turns"]):
                    if t["check"]["status"] != "rejected":
                        continue
                    rejected += 1
                    tree = dict(t["tree"], quoted_names=True)
                    sim = Session()
                    sim._bind(tree)
                    sim._preflight = lambda program, ms: preflight(tree, program)
                    check = sim.check(tree["snapshot"], t["generation"]["raw"], syntax=COMPACT, preview=True)
                    if check["status"] == "valid":
                        valid.append([row["seed"], i])
            result[name][task] = dict(rejected=rejected, preflight_only=valid)
    return result


def test_arms(rules):
    arms = {k: (k, []) for k in ("contact", "quote", "sequence", "menu")}
    if rules["selected"]:
        arms["reviewed"] = ("menu", rules["selected"])
    return arms


def subset(split, name):
    return [pair for pair in split if name != "sequence" or pair[0] == "pick"]


def check(rows, guide, edits, split, fit):
    require([(r["task"], r["seed"], r["language"]) for r in rows] == list(split), "Wrong language split")
    for i, r in enumerate(rows):
        audit_row(r, r["task"], guide, fit, edits, language=split[i][2])
        if i % 2:
            a, b = rows[i-1]["turns"][0], r["turns"][0]
            require(rows[i-1]["instruction"] != r["instruction"] and a["rgb"] == b["rgb"] and
                    a["tree"]["scene"] == b["tree"]["scene"], "Different initial state across languages")


def generate(agent, folder, name, guide, edits, split, fit):
    from .fetch import environment
    images = folder/"images"
    images.mkdir(exist_ok=True)
    target = folder/name
    target.mkdir(exist_ok=True)
    rows = []
    for task in TASKS:
        block = [(s, lang) for t, s, lang in split if t == task]
        if not block:
            continue
        profile = settings(task, guide, fit, edits)
        with environment(task) as env:
            for seed, lang in block:
                file = target/f"{seed}-{lang}.json"
                if not file.exists():
                    row = fetch_trials.episode(env, agent, seed, task, guide, images, profile=profile,
                                               edits=edits, language=lang)
                    save_record(file, row)
                r = read_json(file)
                audit_row(r, task, guide, fit, edits, language=lang)
                rows.append(r)
                o = r["outcome"]
                print(name, task, seed, lang, len(r["turns"]), o["used"], int(o["lifted"]), int(o["held"]),
                      int(o["dropped"]), int(o["strict"]), flush=True)
    return rows


def fit_menu(args, fit):
    args.folder.mkdir(parents=True, exist_ok=args.resume)
    with Inference(args.model) as agent:
        def run(name, edits):
            return generate(agent, args.folder, name, "menu", edits, DEVELOP, fit)

        def verify(rows, edits):
            check(rows, "menu", edits, DEVELOP, fit)
        rules = review.select(run("menu", []), OPTIONS, review.live(agent, args.folder), run, verify)
        save_record(args.folder/"ledger.json", rules)
    print("Selected", rules["selected"])


def load(folder, names, split):
    return {k: [read_json(folder/k/f"{s}-{lang}.json") for _, s, lang in subset(split, k)] for k in names}


def development(root, fit, observations, folder=None):
    archive = root/"interaction-development.jsonl.gz"
    if folder is None:
        frozen = read_json(root/"interaction-policy.json")
        rules = frozen["rules"]
        groups = review.collect(read(archive))
    else:
        rules = read_json(folder/"ledger.json")
        groups = load(folder, ["menu", *review.methods(rules)], DEVELOP)
    require(list(groups) == ["menu", *review.methods(rules)], "Missing trials")
    def verify(rows, edits):
        check(rows, "menu", edits, DEVELOP, fit)
    review.verify(groups, rules, OPTIONS, verify)
    review.verify_views(groups)
    expected = dict(rules=rules, arms={k: list(v) for k, v in test_arms(rules).items()},
                    test=[list(pair) for pair in CONFIRM], dev=review.digest(groups),
                    calibration=fit, diagnostic=observations)
    if folder is None:
        require(expected == frozen, "Changed reviewer, calibration or split")
    else:
        save_rows(archive, review.packed(groups))
        save(root/"interaction-policy.json", expected)
    print("Development", {k: len(review.stats(v)["wins"]) for k, v in groups.items()})
    return expected, groups


def compare(group, a, b):
    passes = paired(group, a, b, lambda o: o["strict"])
    drops = paired(group, a, b, lambda o: o["dropped"])
    before, after = metrics(group[a]), metrics(group[b])
    gain = after["strict"]-before["strict"]
    cheaper = after["output_tokens"] <= .95*before["output_tokens"]
    bounded = all(after[k] <= before[k]*(2 if gain else 1.10) for k in ("input_tokens", "output_tokens"))
    ok = (not passes["lost"] and not drops["gained"] and bounded and (gain >= 3 or cheaper))
    return dict(**passes, drops=drops, supported=ok)


def report(groups, policy):
    arms = test_arms(policy["rules"])
    require(list(groups) == list(arms), "Wrong conditions")
    for name, (guide, edits) in arms.items():
        check(groups[name], guide, edits, subset(CONFIRM, name), policy["calibration"])
    summary, changes = [], {}
    for task in TASKS:
        changes[task] = {}
        for lang in LANGUAGES:
            group = {k: [r for r in rows if r["task"] == task and r["language"] == lang]
                     for k, rows in groups.items() if k != "sequence" or task == "pick"}
            review.verify_views(group)
            for name, rows in group.items():
                summary.append(dict(task=task, language=lang, method=name, **metrics(rows)))
            changes[task][lang] = [compare(group, a, b) for a, b in zip(group, list(group)[1:])]
        changes[task]["en_to_zh"] = {
            k: paired({lang: [r for r in rows if r["task"] == task and r["language"] == lang]
                       for lang in LANGUAGES}, "en", "zh", lambda o: o["strict"])
            for k, rows in groups.items() if k != "sequence" or task == "pick"}
    return table(summary), dict(changes=changes, policy=fingerprint(policy), records=review.digest(groups))


def replay(job):
    from .fetch import environment
    task, rows, fit, guide, edits, pixels = job
    with environment(task) as env:
        for r in rows:
            audit_row(r, task, guide, fit, edits, env, pixels, language=r["language"])
    return len(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("diagnose", "fit", "seal", "confirm", "pack", "audit", "replay"))
    p.add_argument("--model", type=Path)
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--folder", type=Path, default=Path("runs/interaction"))
    p.add_argument("--resume", action="store_true")
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--pixels", action="store_true")
    args = p.parse_args()
    os.environ.setdefault("MUJOCO_GL", "egl")
    root = args.root
    original, data = fetch_study.development(root)
    fit, observations = original["calibration"], diagnostic(data)
    if args.mode == "diagnose":
        for k, v in observations.items():
            print(k, {t: (len(x["preflight_only"]), x["rejected"]) for t, x in v.items()})
        return
    if args.mode == "fit":
        return fit_menu(args, fit)
    frozen, dev = development(root, fit, observations, args.folder if args.mode == "seal" else None)
    if args.mode == "seal":
        return
    arms = test_arms(frozen["rules"])
    if args.mode == "confirm":
        args.folder.mkdir(parents=True, exist_ok=args.resume)
        with Inference(args.model) as agent:
            for name, (guide, edits) in arms.items():
                generate(agent, args.folder, name, guide, edits, subset(CONFIRM, name), fit)
    archive = root/"interaction.jsonl.gz"
    if args.mode in ("confirm", "pack"):
        groups = load(args.folder, arms, CONFIRM)
        csv, changes = report(groups, frozen)
        save_rows(archive, review.packed(groups))
        save(root/"interaction.json", changes)
        with (root/"interaction.csv").open("x") as f:
            f.write(csv)
        print(csv)
        return
    groups = review.collect(read(archive))
    csv, changes = report(groups, frozen)
    require(csv == (root/"interaction.csv").read_text() and changes == read_json(root/"interaction.json"),
            "Report drift")
    print(csv)
    if args.mode == "replay":
        dev_arms = dict(menu=("menu", []))
        dev_arms.update({r["method"]: ("menu", r["edits"]) for r in frozen["rules"]["rounds"] if "method" in r})
        jobs = [(t, rows[i:i+12], fit, *spec[k], args.pixels)
                for block, spec in [(dev, dev_arms), (groups, arms)] for k, entries in block.items()
                for t in TASKS for rows in [[r for r in entries if r["task"] == t]]
                for i in range(0, len(rows), 12)]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            print(sum(pool.map(replay, jobs)), "paired language episodes replayed")


if __name__ == "__main__":
    main()
