"""Retest two frozen point controllers under the same visual operator on fresh offsets."""

import argparse
import gzip
import json
import math
import os
import statistics
from pathlib import Path

from rcl.pose import angle

from .assets import DEFAULT
from .operator import MODEL, REVISION, Operator
from .replay import replay
from .report import HERE, aggregate, compare, episode, read, require, table, verify
from .trials import episode as roll_out
from .workcell import Bench

SEEDS = range(4002, 4383, 4)
STYLES = ("original", "point_only")


def run(args):
    path = args.root/"transfer.jsonl.gz"
    if args.replay:
        rows = list(read(path))
        require([r["seed"] for r in rows] == list(SEEDS), "Missing pair")
    else:
        args.root.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raise FileExistsError(path)
        operator = Operator(args.model)
        rows = []
    benches = {name: Bench(args.assets, args.assets, point_only=name == "point_only") for name in STYLES}
    try:
        for i, seed in enumerate(SEEDS):
            order = STYLES if i % 2 else tuple(reversed(STYLES))
            if args.replay:
                pair = rows[i]
                for name in order:
                    replay(benches[name], pair[name], args.pixels)
            else:
                pair = dict(seed=seed)
                for name in order:
                    images = args.images/f"{name}-{seed}" if args.images else None
                    data = roll_out(operator, benches[name], seed, "offset", images)
                    pair[name] = dict(data, model=MODEL, revision=REVISION)
                rows.append(pair)
            if (i+1) % 8 == 0:
                print(i+1, "pairs complete", flush=True)
    finally:
        for bench in benches.values():
            bench.close()
    stats, comparison = summarize(rows)
    outputs = {"transfer.csv": stats, "transfer.json": json.dumps(comparison, indent=2, allow_nan=False)+"\n"}
    if not args.replay:
        with gzip.GzipFile(filename=str(path), mode="xb", mtime=0) as stream:
            for row in rows:
                stream.write((json.dumps(row, separators=(",", ":"), allow_nan=False)+"\n").encode())
    for key, data in outputs.items():
        if args.replay:
            require(data == (args.root/key).read_text(), "Different report for "+key)
        else:
            with (args.root/key).open("x") as stream:
                stream.write(data)
    print(stats)
    print(comparison)


def summarize(rows):
    results = {style: [] for style in STYLES}
    drift = {style: [] for style in STYLES}
    same = 0
    for r in rows:
        x, y = (r[style] for style in STYLES)
        require(x["seed"] == y["seed"] == r["seed"], "Unpaired cases")
        for key in ("points", "colors", "goals", "instruction", "initial", "model", "revision"):
            require(x[key] == y[key], "Different initial "+key)
        for key in ("observation", "rgb_sha256"):
            require(x["steps"][0][key] == y["steps"][0][key], "Initial views differ")
        same += x["steps"][0]["source"] == y["steps"][0]["source"]
        for name in STYLES:
            info = r[name]
            verify(info)
            require(info["family"] == "offset" and info["variant"] == "offset", "Unexpected condition")
            results[name].append(dict(episode("transfer", info), variant=name))
            side, = info["goals"]
            q0, q1 = (state[side]["orientation_xyzw"] for state in (info["initial"], info["steps"][-1]["after"]))
            drift[name].append(math.degrees(angle(q0, q1)))
    stats = []
    for name in STYLES:
        angles = drift[name]
        group = results[name]
        stats.append(dict(aggregate(group, "offset"), mean_deg=round(statistics.mean(angles), 5),
                          max_deg=round(max(angles), 5),
                          also_within_5deg=sum(a <= 5 and b["passed"] for a, b in zip(angles, group))))
    return table(stats), dict(compare(*results.values()), identical_first_responses=same)


if __name__ == "__main__":
    os.environ.setdefault("MUJOCO_GL", "egl")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=HERE)
    p.add_argument("--model", type=Path)
    p.add_argument("--assets", type=Path, default=DEFAULT)
    p.add_argument("--images", type=Path)
    p.add_argument("--replay", action="store_true")
    p.add_argument("--pixels", action="store_true")
    run(p.parse_args())
