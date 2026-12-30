"""Audit the offline aggregates and every measured X5 midpoint without a model."""

import argparse
import csv
import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path

from integrations.rua.report import read, require, table
from rcl import compile_rcl

HERE = Path(__file__).resolve().parent
RESULTS = HERE.parents[1]/"results/robodojo"


def records(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def near(a, b, where):
    require(math.isclose(float(a), float(b), rel_tol=1e-8, abs_tol=1.1e-6), "Mismatch in "+where)


def offline(root):
    training, folder = root/"training", root/"offline"
    index = json.loads((training/"index.json").read_text())
    manifest = json.loads((folder/"manifest.json").read_text())
    raw = (HERE/"policy/RCL/data_manifest.json").read_bytes()
    order = json.loads(raw)
    require(order["revision"] == index["revision"] == manifest["revision"], "Different demonstrations")
    require(hashlib.sha256(raw).hexdigest() == manifest["manifest"], "Different source hashes")
    require(index["episodes"] == len(order["videos"]) == 3500 and len(index["tasks"]) == 35, "Bad input counts")
    for name, prefix in [("dyadic", ""), ("dense", "dense_")]:
        config = json.loads((training/name/"config.json").read_text())
        log = list(map(json.loads, (training/name/"history.jsonl").read_text().splitlines()))
        require(len(log) == config["epochs"] == 40 and config["seed"] == 0, "Incomplete training log")
        require(config["training_windows"] == index["windows"]["train"] and
                config["validation_windows"] == index["windows"]["validation"], "Different training split")
        require(config["weights_sha256"] == manifest[prefix+"weights"] and
                config["manifest_sha256"] == manifest["manifest"], "Checkpoint mismatch")
        require(config["best_epoch"] == min(log, key=lambda r: r["objective"])["epoch"], "Wrong validation selection")
    summary = records(folder/"summary.csv")
    by_method, by_task = defaultdict(list), defaultdict(list)
    expected = [i for i in range(3500) if i % 100 >= 90]
    for r in records(folder/"episodes.csv"):
        require(index["tasks"][int(r["episode"])//100] == r["task"], "Unexpected episode label")
        by_method[r["method"]].append(r)
        by_task[r["method"], r["task"]].append(r)
    require(len(summary) == len(by_method) == 8 and len(by_task) == 280, "Missing condition")
    for rows in by_method.values():
        require(sorted(int(r["episode"]) for r in rows) == expected, "Incomplete or repeated held-out episode")
    tasks = records(folder/"tasks.csv")
    require(len(tasks) == len(by_task) and {(r["method"], r["task"]) for r in tasks} == set(by_task),
            "Incomplete task summary")
    for item in summary + tasks:
        rows = by_task[item["method"], item["task"]] if "task" in item else by_method[item["method"]]
        n = sum(int(r["windows"]) for r in rows)
        require(n == int(item["windows"]) and (n == manifest["windows"] or "task" in item), "Window count")
        for metric in ("mm", "deg", "pp"):
            value = sum(float(r[metric])*int(r["windows"]) for r in rows)/n
            near(item[metric], value, item["method"]+" "+metric)
    histogram = manifest["groups_histogram"]
    require(sum(histogram) == index["windows"]["test"] == manifest["windows"] and
            manifest["arm_ticks"] == 16*sum(histogram), "Different horizon")
    groups = sum(i*n for i, n in enumerate(histogram))/sum(histogram)
    near(groups, manifest["mean_groups"], "mean groups")
    near(1-groups/8, manifest["group_reduction"], "group reduction")
    near(1-manifest["mean_bytes"]/manifest["dense_mean_bytes"], manifest["byte_reduction"], "byte reduction")
    require(not manifest["rcl"]["violations"] and all(
        manifest["rcl"]["maximum"][m] <= limit for m, limit in zip(("mm", "deg", "pp"), [2, 1, 2])),
        "Reported bound exceeded")
    print(f"{len(summary)} methods, {len(expected)} episodes each, {sum(histogram)} windows per method")
    return {int(r["episode"]): int(r["windows"]) for r in by_method["rcl"]}


def merge(root, windows):
    starts = read(root/"initial.jsonl.gz")
    programs = read(root/"offline/midpoints.jsonl.gz")
    data, beyond = [], set()
    for start, row in zip(starts, programs, strict=True):
        i = row["episode"]
        require(start["episode"] == i and start["frame"] == row["frame"] == windows[i]//2*8, "Wrong midpoint")
        steps = compile_rcl(row["source"])["steps"]
        require(len(steps) == row["groups"], "Changed program")
        # Nominal X5 command gap in mm = -10 + 54 * (1 - closure).
        # The physical lower stop is 0 mm. How far past it is the final target?
        if any(10/54-(1-a["fraction"]) > 0.08 for a in steps[-1]["do"] if a["op"] == "curl"):
            beyond.add(i)
        data.append(dict(row, **start))
    require([r["episode"] for r in data] == sorted(windows), "Unexpected program order")
    return data, beyond


def verify_engine(root, name, data, beyond):
    from .tracking import summarize
    folder = root/name
    observed = list(read(folder/"measurements.jsonl.gz"))
    result, rows = summarize(data, observed)
    result["backend"] = name

    def compare(actual, expected, key="summary"):
        if isinstance(actual, dict):
            require(actual.keys() == expected.keys(), "Incomplete "+key)
            for k in actual:
                compare(actual[k], expected[k], key+"."+k)
        elif isinstance(actual, float):
            near(actual, expected, key)
        else:
            require(actual == expected, "Changed "+key)

    compare(result, json.loads((folder/"summary.json").read_text()))
    require(table(list(rows)) == (folder/"windows.csv").read_text(), "Changed feedback rows")
    missed = {r["episode"] for r in rows if not r["grip_ok"]}
    require(missed <= beyond, "Unexpected gripper miss outside overdrive subset")
    print(f"{name}     pose {result['pose_ok']}, full {result['full_ok']}, "
          f"gripper misses {len(missed)} of {len(beyond)} overdrive windows")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=RESULTS)
    p.add_argument("--offline-only", action="store_true", help="Python standard library only")
    p.add_argument("--inputs", type=Path, help="Write fresh JSONL input for tracking.py")
    args = p.parse_args()
    windows = offline(args.root)
    data, beyond = merge(args.root, windows)
    if args.inputs:
        args.inputs.parent.mkdir(exist_ok=True, parents=True)
        with args.inputs.open("x") as stream:
            for row in data:
                stream.write(json.dumps(row, allow_nan=False, separators=(",", ":"))+"\n")
    if not args.offline_only:
        for name in ("mujoco", "isaac"):
            verify_engine(args.root, name, data, beyond)


if __name__ == "__main__":
    main()
