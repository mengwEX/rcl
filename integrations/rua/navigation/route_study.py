"""Separate route-plan confirmation after the first Maze development run exhausted batch time."""

import argparse
import gc
import os
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..contact.evidence import ROOT, paired
from ..contact.fetch_improve import save_record
from ..contact.inference import Inference
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import routes, trials
from .calibration import ROBOTS, strict
from .improve import DEV, ROBOT
from .route_evidence import audit, first_id, metrics

TEST = tuple(range(15264, 15336))


def nominate(rows, tried):
    counts = Counter()
    for r in rows:
        if strict(r["outcome"]):
            continue
        labels = trials.registration(r["seed"])[0]
        if first_id(r) not in (None, labels[0]):
            counts["legend"] += 1
        if r["outcome"]["reached"] == 4:
            counts["remaining"] += 1
        for t in r["turns"]:
            result, raw = t["result"], t["generation"]["raw"]
            if result["status"] == "rejected" and "\n" in raw.strip():
                counts["exact"] += 1
            if result["status"] == "rejected" and "body.route" in raw:
                counts["ordered"] += 1
            if result.get("preview") and tuple(call[8:-1] for call in result["preview"]["legs"]) != labels:
                counts["legend"] += 1
    keys = sorted(k for k, n in counts.items() if n >= 2 and k not in tried)
    return (max(keys, key=counts.get) if keys else None), dict(sorted(counts.items()))


def compare(a, b):
    before, after = metrics(a), metrics(b)
    change = paired(dict(old=a, new=b), "old", "new", strict)
    cost = all(after[k] <= before[k]*(2 if change["gained"] else 1.10) for k in ("input_tokens", "output_tokens"))
    gain = bool(change["gained"]) or (after["output_tokens"] <= .95*before["output_tokens"] and
                                     after["rejected"] <= before["rejected"])
    ok = cost and gain and not change["lost"] and not after["falls"] and after["wall_episodes"] <= before["wall_episodes"]
    return dict(accept=ok, cost=cost, metrics=after, gained=change["gained"], lost=change["lost"])


def learn(initial, run):
    def verify(rows, edits):
        require([r["seed"] for r in rows] == list(DEV) and
                all(r["robot"] == ROBOT and r["edits"] == edits and r["routes"] and r["color"] for r in rows),
                "Use route discovery data only")
    trials_log, tried, edits = [], [], []
    verify(initial, [])
    rows = initial
    for i in range(1, 5):
        change, evidence = nominate(rows, tried)
        if change is None:
            break
        tried.append(change)
        options = edits+[change]
        result = run(f"trial{i}", options)
        verify(result, options)
        decision = compare(rows, result)
        trials_log.append(dict(edits=options, evidence=evidence, **decision))
        if decision["accept"]:
            edits, rows = options, result
    return dict(selected=edits, rounds=trials_log, initial=metrics(initial), final=metrics(rows))


def config(name, rules):
    edits = rules["selected"] if name in ("learned", "gray") else []
    if name.startswith("trial"):
        edits = rules["rounds"][int(name[5:])-1]["edits"]
    return name != "step", edits, name != "gray"


def methods(rules):
    return ["step", "route"]+(["learned"] if rules["selected"] else [])+["gray"]


def generate(agent, folder, robot, method, split, params, options):
    from rcl.sim.backend import maze_environment
    directory, images = folder/robot/method, folder/"images"
    directory.mkdir(exist_ok=True, parents=True)
    images.mkdir(exist_ok=True)
    enabled, edits, color = options
    data = []
    with maze_environment(robot) as env:
        for seed in split:
            f = directory/f"{seed}.json"
            if not f.exists():
                row = routes.episode(env, robot, seed, params, agent, enabled, edits, color=color, images=images)
                save_record(f, row)
            row = read_json(f)
            audit(row, robot, seed, params, *options)
            data.append(row)
            o = row["outcome"]
            print(robot, method, seed, len(row["turns"]), o["ticks"], o["reached"], o["wall_ticks"],
                  o["held_ticks"], int(strict(o)), flush=True)
    del env
    gc.collect()
    return data


def fit(args, cal):
    args.folder.mkdir(parents=True, exist_ok=args.resume)
    with Inference(args.model) as agent:
        def run(method, edits):
            return generate(agent, args.folder, ROBOT, method, DEV, cal[ROBOT], (method != "step", edits, True))
        run("step", [])
        rules = learn(run("route", []), run)
    save_record(args.folder/"ledger.json", rules)
    print(rules)


def validate(data, robot, names, seeds, rules, params):
    require(list(data) == names, "Changed route conditions")
    for name in names:
        rows = data[name]
        require([r["seed"] for r in rows] == list(seeds), "Incomplete route block")
        for r, base in zip(rows, data["step"]):
            audit(r, robot, r["seed"], params, *config(name, rules))
            t, u = r["turns"][0], base["turns"][0]
            require(t["tree"]["scene"] == u["tree"]["scene"] and
                    (name == "gray" or t["rgb"] == u["rgb"]), "Different paired observations")


def load(folder, robot, names, seeds):
    return {name: [read_json(folder/robot/name/f"{s}.json") for s in seeds] for name in names}


def collect(records):
    group = {}
    for item in records:
        group.setdefault(item["row"]["robot"], {}).setdefault(item["condition"], []).append(item["row"])
    return group


def pack(group):
    return [dict(condition=k, row=r) for data in group.values() for k, rows in data.items() for r in rows]


def development(root, cal, folder=None):
    if folder:
        rules = read_json(folder/"ledger.json")
    else:
        frozen = read_json(root/"route-policy.json")
        rules = frozen["rules"]
    names = ["step", "route"]+[f"trial{i+1}" for i in range(len(rules["rounds"]))]
    archive = root/"route-development.jsonl.gz"
    if folder:
        data = load(folder, ROBOT, names, DEV)
    else:
        records = collect(read(archive))
        require(list(records) == [ROBOT], "Wrong discovery robot")
        data = records[ROBOT]
    validate(data, ROBOT, names, DEV, rules, cal[ROBOT])
    require(learn(data["route"], lambda m, e: data[m]) == rules, "Route selection drift")
    expected = dict(rules=rules, params=cal, test=list(TEST), dev=fingerprint(data))
    if folder:
        save(root/"route-policy.json", expected)
        save_rows(archive, pack({ROBOT: data}))
    else:
        require(expected == frozen, "Changed controller, development rows or split")
    return expected, data


def report(data, frozen):
    require(list(data) == list(ROBOTS), "Missing robot")
    rules, cal = frozen["rules"], frozen["params"]
    names = methods(rules)
    primary = "learned" if "learned" in names else "route"
    summary, changes = [], {}
    for robot, group in data.items():
        validate(group, robot, names, TEST, rules, cal[robot])
        scores = {k: metrics(group[k]) for k in names}
        summary += [dict(robot=robot, method=k, **v) for k, v in scores.items()]
        comparisons = [("step", "route"), ("gray", primary)]
        if primary != "route":
            comparisons.append(("route", "learned"))
        changes[robot] = []
        for a, b in comparisons:
            diff = paired(group, a, b, strict)
            old, new = scores[a], scores[b]
            delta = new["strict"]-old["strict"]
            if a == "gray":
                ok = delta >= 12 and new["first_correct"] >= old["first_correct"]+12
            else:
                efficient = (not diff["lost"] and new["calls"] <= .75*old["calls"] and
                             new["output_tokens"] <= old["output_tokens"])
                ok = (delta >= 12 or efficient) and new["strict"] >= 36 and new["wall_episodes"] <= 7
            changes[robot].append(dict(**diff, supported=ok and new["falls"] <= old["falls"]))
    return table(summary), dict(changes=changes, records=fingerprint(data), policy=fingerprint(frozen))


def replay(job):
    from rcl.sim.backend import maze_environment
    robot, method, seeds, params, rules, pixels = job
    with maze_environment(robot) as env:
        for r in seeds:
            audit(r, robot, r["seed"], params, *config(method, rules), env=env, pixels=pixels)
    del env
    gc.collect()
    return len(seeds)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("fit", "seal", "confirm", "pack", "audit", "replay"))
    p.add_argument("--folder", type=Path, default=Path("runs/route"))
    p.add_argument("--model", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--pixels", action="store_true")
    p.add_argument("--root", type=Path, default=ROOT)
    args = p.parse_args()
    os.environ.setdefault("MUJOCO_GL", "egl")
    root = args.root
    profiles = read_json(root/"maze-policy.json")["calibration"]["profiles"]
    cal = {r: profiles[r]["params"] for r in ROBOTS}
    if args.mode == "fit":
        return fit(args, cal)
    frozen, dev = development(root, cal, args.folder if args.mode == "seal" else None)
    rules = frozen["rules"]
    names = methods(rules)
    print("Verified development", {k: metrics(v)["strict"] for k, v in dev.items()})
    if args.mode == "seal":
        return
    if args.mode == "confirm":
        args.folder.mkdir(exist_ok=args.resume, parents=True)
        with Inference(args.model) as agent:
            for robot in ROBOTS:
                for name in names:
                    generate(agent, args.folder, robot, name, TEST, cal[robot], config(name, rules))
    archive = root/"route.jsonl.gz"
    if args.mode in ("confirm", "pack"):
        data = {r: load(args.folder, r, names, TEST) for r in ROBOTS}
        csv, changes = report(data, frozen)
        save_rows(archive, pack(data))
        save(root/"route.json", changes)
        with (root/"route.csv").open("x") as f:
            f.write(csv)
        print(csv)
        return
    data = collect(read(archive))
    csv, changes = report(data, frozen)
    require(csv == (root/"route.csv").read_text() and changes == read_json(root/"route.json"), "Route report drift")
    print(csv)
    if args.mode == "replay":
        jobs = [(robot, name, rows[i:i+12], cal[robot], rules, args.pixels)
                for robot, group in [(ROBOT, dev), *data.items()] for name, rows in group.items()
                for i in range(0, len(rows), 12)]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            print(sum(pool.map(replay, jobs)), "routes replayed")


if __name__ == "__main__":
    main()
