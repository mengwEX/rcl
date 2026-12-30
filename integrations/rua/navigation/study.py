"""Freeze and verify paired RGB navigation trials with and without a base command."""

import argparse
import gc
import math
import os
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
from pathlib import Path

from rcl.adapter import Adapter
from rcl.compact import catalog

from ..contact.evidence import ROOT, audit_turns, paired, usage
from ..contact.fetch_improve import save_record
from ..contact.inference import Inference
from ..contact.push import repeated
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import calibration, improve, trials
from .calibration import ROBOTS, strict

TEST = tuple(range(11232, 11304))


def methods(rules):
    return ("hand", "travel") + (("learned",) if rules["selected"] else ()) + ("gray",)


def settings(rules, method):
    if method.startswith("trial"):
        return rules["rounds"][int(method[5:])-1]["edits"]
    return rules["selected"] if method in ("learned", "gray") else []


def profile(cal, method, robot):
    return None if method == "hand" else cal["profiles"][robot]["params"]


def rows(folder, robot, method, seeds):
    return [read_json(folder/robot/method/f"{s}.json") for s in seeds]


def run(agent, folder, robot, method, seeds, cal, edits):
    from rcl.sim.backend import maze_environment
    directory, images = folder/robot/method, folder/"images"
    directory.mkdir(exist_ok=True, parents=True)
    images.mkdir(exist_ok=True)
    params = profile(cal, method, robot)
    with maze_environment(robot) as env:
        for seed in seeds:
            path = directory/f"{seed}.json"
            if not path.exists():
                r = trials.episode(env, robot, seed, agent, method, params, edits, images)
                save_record(path, r)
            else:
                r = read_json(path)
            require(r["seed"] == seed, "Wrong scene")
            audit_row(r, robot, method, params, edits)
            o = r["outcome"]
            print(robot, method, seed, len(r["turns"]), o["ticks"], o["reached"], o["wall_ticks"],
                  o["held_ticks"], int(strict(o)), flush=True)
    del env
    gc.collect()
    return rows(folder, robot, method, seeds)


def audit_row(r, robot, method, params, edits, env=None, pixels=False, frames=None):
    ids, palette, request = trials.registration(r["seed"])
    require((r["robot"], r["method"], r["instruction"]) == (robot, method, request),
            "Changed robot, method or instruction")
    first, end = r["turns"][0]["tree"], r["end"]
    require(first["robot"] == robot+"-maze-v0" and first["scene"]["remaining_ms"] == 20000,
            "Wrong initial robot or clock")
    for tree in [t["tree"] for t in r["turns"]]+[end]:
        s = tree["scene"]
        require(s["objects"] == first["scene"]["objects"] and s["tick_ms"] == 20,
                "Landmark or control clock changed")
        require([s["objects"][name]["position_m"][:2] for name in ids] == [[3., 0.], [3., 6.], [6., 6.]],
                "Incorrect registered locations")
        require(("go" in tree["nodes"][0]["actions"]) == (method != "hand"), "Wrong base capabilities")
    host = None
    camera_context = nullcontext()
    if env is not None:
        from .maze import Driver, Recorder
        record = Recorder(env, robot, r["seed"], frames)
        driver = Driver(record.u, robot, ids, record.apply, params)
        host = Adapter(driver)
        if pixels:
            from .camera import overhead
            camera_context = overhead(record.u)

    def build(tree, history):
        return trials.view(tree, catalog(tree), request, history, edits)

    with camera_context as camera:
        def capture():
            return camera(driver.points, palette, color=method != "gray")
        audit_turns(r, trials.role(edits), trials.LIMIT, build,
                    lambda raw, value: trials.feedback(raw, value, edits),
                    repeated, host, capture if camera else None)
    o = r["outcome"]
    done = o["terminated"] or o["truncated"]
    require(o["ticks"] == end["scene"]["tick"] and len(o["hits"]) == o["reached"] <= 4
            and o["hits"] == sorted(set(o["hits"])) and all(1 <= t <= o["ticks"] for t in o["hits"])
            and end["scene"]["remaining_ms"] == (0 if done else 20000-o["ticks"]*20)
            and o["truncated"] == (o["ticks"] == 1000)
            and 0 <= o["held_ticks"] <= o["ticks"] and 0 <= o["wall_ticks"] <= o["ticks"]
            and o["final_m"] == math.dist(end["scene"]["body_origin_m"][:2], [6., 6.])
            and o["passed"] == ((o["episode_return"] >= 1200) if done else None)
            and len(bytes.fromhex(o["trace_sha256"])) == 32, "Wrong physics summary")
    if host:
        require(o == record.outcome(), "Physical rollout changed")


def verify(data, cal, rules, robot, seeds):
    for method, records in data.items():
        require([r["seed"] for r in records] == list(seeds), "Missing or reordered seeds")
        for row, control in zip(records, data["hand"]):
            audit_row(row, robot, method, profile(cal, method, robot), settings(rules, method))
            a, b = row["turns"][0], control["turns"][0]
            require(a["tree"]["scene"] == b["tree"]["scene"] and
                    (a["rgb"] != b["rgb"]) == (method == "gray"), "Initial inputs are not paired")


def metrics(records):
    outcomes = [r["outcome"] for r in records]
    use = usage(records)
    use.pop("errors")
    return dict(episodes=len(records), strict=sum(bool(strict(o)) for o in outcomes),
                passed=sum(o["passed"] is True for o in outcomes),
                complete=sum(o["ticks"] == 1000 for o in outcomes),
                crossed=sum(o["reached"] == 4 for o in outcomes),
                held=sum(o["held_ticks"] >= 50 for o in outcomes),
                wall_episodes=sum(o["wall_ticks"] > 0 for o in outcomes), falls=sum(o["terminated"] for o in outcomes),
                first_correct=sum(improve.first_named(r) == trials.registration(r["seed"])[0][0] for r in records),
                mean_return=round(sum(o["episode_return"] for o in outcomes)/len(records), 2), **use)


def fit(args, cal):
    args.folder.mkdir(exist_ok=args.resume, parents=True)
    with Inference(args.model) as agent:
        def dev(m, edits=()):
            return run(agent, args.folder, improve.ROBOT, m, improve.DEV, cal, edits)
        dev("hand")
        rules = improve.select(dev("travel"), lambda i, changes: dev(f"trial{i}", changes))
    save_record(args.folder/"ledger.json", rules)
    print(rules)


def develop(root, cal, folder=None):
    if folder:
        rules = read_json(folder/"ledger.json")
        names = ["hand", "travel"]+[f"trial{i+1}" for i in range(len(rules["rounds"]))]
        data = {m: rows(folder, improve.ROBOT, m, improve.DEV) for m in names}
        frozen = dict(rules=rules, calibration=cal, dev=fingerprint(data), test=list(TEST))
    else:
        frozen = read_json(root/"maze-policy.json")
        rules = frozen["rules"]
        data = {}
        for r in read(root/"maze-development.jsonl.gz"):
            data.setdefault(r["method"], []).append(r)
    verify(data, cal, rules, improve.ROBOT, improve.DEV)
    require(improve.select(data["travel"], lambda i, e: data[f"trial{i}"]) == rules,
            "Wrong selection history")
    require(frozen["dev"] == fingerprint(data) and cal == frozen["calibration"] and frozen["test"] == list(TEST),
            "Changed split, calibration or discovery records")
    if folder:
        save(root/"maze-policy.json", frozen)
        save_rows(root/"maze-development.jsonl.gz", [r for records in data.values() for r in records])
    return frozen, data


def report(data, frozen):
    summary, changes = [], {}
    rules = frozen["rules"]
    primary = "learned" if rules["selected"] else "travel"
    for robot, group in data.items():
        require(list(group) == list(methods(rules)), "Unexpected methods")
        verify(group, frozen["calibration"], rules, robot, TEST)
        scores = {name: metrics(records) for name, records in group.items()}
        summary.extend(dict(robot=robot, method=m, **row) for m, row in scores.items())
        comparisons = [("hand", "travel"), ("gray", primary)]
        if primary == "learned":
            comparisons.append(("travel", primary))
        changes[robot] = []
        for base, candidate in comparisons:
            delta = paired(group, base, candidate, strict)
            a, b = scores[base], scores[candidate]
            diff = b["strict"]-a["strict"]
            if base == "travel":
                better = diff >= 3 or b["output_tokens"]*100 <= 95*a["output_tokens"]
                ok = not delta["lost"] and better and b["wall_episodes"] <= a["wall_episodes"]
            elif base == "gray":
                ok = diff >= 12 and b["first_correct"]-a["first_correct"] >= 12
            else:
                ok = diff >= 12 and b["wall_episodes"] <= a["wall_episodes"]
            changes[robot].append(dict(**delta, supported=ok and b["falls"] <= a["falls"]))
    return table(summary), dict(changes=changes, records=fingerprint(data), policy=fingerprint(frozen))


def replay(chunk):
    from rcl.sim.backend import maze_environment
    robot, method, params, edits, records, pixels = chunk
    with maze_environment(robot) as env:
        for row in records:
            audit_row(row, robot, method, params, edits, env, pixels)
    del env
    gc.collect()
    return len(records)


def main(args):
    root = args.root
    cal = calibration.select(list(read(root/"maze-calibration.jsonl.gz")))
    if args.mode == "fit":
        return fit(args, cal)
    frozen, dev = develop(root, cal, args.folder if args.mode == "seal" else None)
    rules = frozen["rules"]
    names = methods(rules)
    if args.mode == "seal":
        print("Frozen development policy", names)
        return
    if args.mode == "confirm":
        args.folder.mkdir(exist_ok=args.resume, parents=True)
        with Inference(args.model) as agent:
            for robot in ROBOTS:
                for m in names:
                    run(agent, args.folder, robot, m, TEST, cal, settings(rules, m))
    if args.mode in ("pack", "confirm"):
        data = {robot: {m: rows(args.folder, robot, m, TEST) for m in names} for robot in ROBOTS}
        csv, changes = report(data, frozen)
        save_rows(root/"maze.jsonl.gz", [r for group in data.values() for records in group.values() for r in records])
        save(root/"maze.json", changes)
        with (root/"maze.csv").open("x") as f:
            f.write(csv)
        print(csv)
        return
    data = {robot: {} for robot in ROBOTS}
    for r in read(root/"maze.jsonl.gz"):
        data[r["robot"]].setdefault(r["method"], []).append(r)
    csv, changes = report(data, frozen)
    require(csv == (root/"maze.csv").read_text() and changes == read_json(root/"maze.json"), "Report differs")
    print(csv)
    if args.mode == "replay":
        chunks = []
        for robot, group in [(improve.ROBOT, dev), *data.items()]:
            for m, records in group.items():
                for i in range(0, len(records), 12):
                    chunks.append((robot, m, profile(cal, m, robot), settings(rules, m),
                                   records[i:i+12], args.pixels))
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            print(sum(pool.map(replay, chunks)), "Maze episodes replayed")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("fit", "seal", "confirm", "pack", "audit", "replay"))
    p.add_argument("--folder", type=Path, default=Path("runs/maze"))
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--model", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--pixels", action="store_true")
    os.environ.setdefault("MUJOCO_GL", "egl")
    main(p.parse_args())
