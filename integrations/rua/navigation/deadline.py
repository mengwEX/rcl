"""A separate paired study of finishing a multi-waypoint route on the episode clock."""

import argparse
import gc
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..contact.evidence import ROOT, paired
from ..contact.inference import Inference
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import route_study as base
from .calibration import ROBOTS, strict
from .improve import DEV, ROBOT
from .route_evidence import audit, metrics

TEST = tuple(range(18000, 18072))
METHODS = dict(exact=["exact"], terminal=["exact", "terminal"], hold=["exact", "deadline"],
               gray=["exact", "deadline"])


def options(name):
    return True, METHODS[name], name != "gray"


def examine(group, robot, seeds, names, params):
    require(list(group) == list(names), "Wrong route methods")
    for name, rows in group.items():
        require([r["seed"] for r in rows] == list(seeds), "Changed split or missing route")
        for r, base_row in zip(rows, group["exact"]):
            audit(r, robot, r["seed"], params, *options(name))
            t, u = r["turns"][0], base_row["turns"][0]
            require(t["tree"]["scene"] == u["tree"]["scene"] and
                    (t["rgb"] == u["rgb"]) == (name != "gray"), "Mismatched starting views")
    return {k: metrics(v) for k, v in group.items()}


def development(root, cal, folder=None):
    # The first control is retained byte-for-byte from the earlier discovery study.
    _, original = base.development(root, cal)
    archive = root/"hold-development.jsonl.gz"
    names = ["terminal", "hold"]
    if folder is None:
        data = base.collect(read(archive))
        require(list(data) == [ROBOT], "Unexpected development robot")
        new = data[ROBOT]
    else:
        new = base.load(folder, ROBOT, names, DEV)
    require(list(new) == names, "Unexpected discovery conditions")
    group = dict(exact=original["trial2"], **new)
    scores = examine(group, ROBOT, DEV, list(group), cal[ROBOT])
    expected = dict(params=cal, test=list(TEST), methods=METHODS, discovery=fingerprint(group),
                    metrics=scores, comparisons=[base.compare(group["exact"], group[k]) for k in names])
    if folder is not None:
        save_rows(archive, base.pack({ROBOT: new}))
        save(root/"hold-policy.json", expected)
    else:
        require(expected == read_json(root/"hold-policy.json"), "Changed policy or development evidence")
    print("Development", {k: v["strict"] for k, v in scores.items()})
    return expected, new


def compare(group, old, new, scores):
    delta = paired(group, old, new, strict)
    a, b = scores[old], scores[new]
    if old == "gray":
        ok = b["strict"]-a["strict"] >= 12 and b["first_correct"]-a["first_correct"] >= 12
    else:
        efficient = (not delta["lost"] and b["calls"] <= .75*a["calls"]
                     and b["output_tokens"] <= a["output_tokens"])
        ok = ((b["strict"]-a["strict"] >= 12 or efficient) and b["strict"] >= 36
              and b["wall_episodes"] <= 7 and b["wall_episodes"] <= a["wall_episodes"])
    return dict(**delta, supported=ok and b["falls"] <= a["falls"])


def report(data, frozen):
    require(list(data) == list(ROBOTS), "Missing robot")
    rows, changes = [], {}
    for robot, group in data.items():
        scores = examine(group, robot, TEST, METHODS, frozen["params"][robot])
        rows.extend(dict(robot=robot, method=k, **s) for k, s in scores.items())
        changes[robot] = [compare(group, a, b, scores) for a, b in
                          [("exact", "terminal"), ("exact", "hold"), ("terminal", "hold"), ("gray", "hold")]]
    return table(rows), dict(changes=changes, records=fingerprint(data), policy=fingerprint(frozen))


def replay(job):
    from rcl.sim.backend import maze_environment
    robot, name, rows, params, pixels = job
    with maze_environment(robot) as env:
        for r in rows:
            audit(r, robot, r["seed"], params, *options(name), env=env, pixels=pixels)
    del env
    gc.collect()
    return len(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("fit", "seal", "confirm", "pack", "audit", "replay"))
    p.add_argument("--folder", type=Path, default=Path("runs/hold"))
    p.add_argument("--model", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--pixels", action="store_true")
    p.add_argument("--root", type=Path, default=ROOT)
    args = p.parse_args()
    os.environ.setdefault("MUJOCO_GL", "egl")
    root = args.root
    cal = read_json(root/"route-policy.json")["params"]
    if args.mode == "fit":
        args.folder.mkdir(exist_ok=args.resume, parents=True)
        with Inference(args.model) as agent:
            for name in ["terminal", "hold"]:
                base.generate(agent, args.folder, ROBOT, name, DEV, cal[ROBOT], options(name))
        return
    frozen, dev = development(root, cal, args.folder if args.mode == "seal" else None)
    if args.mode == "seal":
        return
    if args.mode == "confirm":
        args.folder.mkdir(exist_ok=args.resume, parents=True)
        with Inference(args.model) as agent:
            for robot in ROBOTS:
                for name in METHODS:
                    base.generate(agent, args.folder, robot, name, TEST, cal[robot], options(name))
    archive = root/"hold.jsonl.gz"
    if args.mode in ("confirm", "pack"):
        data = {r: base.load(args.folder, r, METHODS, TEST) for r in ROBOTS}
        csv, changes = report(data, frozen)
        save_rows(archive, base.pack(data))
        save(root/"hold.json", changes)
        with (root/"hold.csv").open("x") as f:
            f.write(csv)
        print(csv)
        return
    data = base.collect(read(archive))
    csv, changes = report(data, frozen)
    require(csv == (root/"hold.csv").read_text() and changes == read_json(root/"hold.json"), "Report drift")
    print(csv)
    if args.mode == "replay":
        jobs = [(robot, name, rows[i:i+12], cal[robot], args.pixels)
                for robot, group in [(ROBOT, dev), *data.items()] for name, rows in group.items()
                for i in range(0, len(rows), 12)]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            print(sum(pool.map(replay, jobs)), "new routes replayed")


if __name__ == "__main__":
    main()
