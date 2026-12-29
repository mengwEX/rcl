"""Check every record against the manifest. Produce compact tables from raw data."""

import argparse
import csv
import gzip
import json
import math
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path
from statistics import mean

from rcl import compile_rcl
from rcl.language import budget


def wilson(k, n):
    if not n:
        return None, None
    p, z = k / n, 1.95996398454
    center = p + z * z / (2 * n)
    delta = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)
    return tuple(round(100 * (center + sign * delta) / (1 + z * z / n), 1) for sign in (-1, 1))


def read(folder):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    expected = {(task, robot, variant, seed)
                for task, robot in product(manifest["tasks"], manifest["robots"])
                for variant in manifest["cases"][task]
                for seed in range(manifest["start"], manifest["start"] + manifest["count"])}
    initial = {}
    shared = None
    records = []
    with gzip.open(folder / "episodes.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            s = row["stats"]
            task, seed = s["task"], s["seed"]
            key = (task, row["robot"], row["variant"], seed)
            if key not in expected:
                raise ValueError(f"Duplicate or unexpected episode {key}")
            expected.remove(key)
            paired = task, row["robot"], seed
            if initial.setdefault(paired, row["initial"]) != row["initial"]:
                raise ValueError(f"Initial observations do not match: {paired}")
            if (s["passed"] != (s["episode_return"] >= s["success_bar"])
                    or not (s["terminated"] or s["truncated"])):
                raise ValueError(f"Invalid score or incomplete episode: {key}")
            if manifest.get("suite") in ("portable", "fingers"):
                first = row["batches"][0]["source"]
                if shared is not None and first != shared:
                    raise ValueError(f"Transfer script differs: {key}")
                shared = first
            elapsed = 0
            previous = None
            for batch in row["batches"]:
                result = batch["result"]
                ir = compile_rcl(batch["source"])
                if ir["profile"] != row["profile"] or result["elapsed_ms"] > budget(ir["steps"]):
                    raise ValueError(f"Invalid RCL program or time: {key}")
                if previous and result["before"] != previous:
                    raise ValueError(f"Snapshot chain broken: {key}")
                previous = result["after"]
                elapsed += result["elapsed_ms"]
                if elapsed != result["episode"]["elapsed_ms"] or result["status"] == "rejected":
                    raise ValueError(f"Unexpected batch timing or rejection: {key}")
            if (elapsed != 20 * s["ticks"] or row["batches"][-1]["result"]["episode"] != s):
                raise ValueError(f"Invalid final state: {key}")
            records.append(row)
    if expected or len(records) != manifest["episodes"]:
        raise ValueError(f"Missing records: {len(expected)}")
    return records


def describe(row):
    s = row["stats"]
    batches = row["batches"]
    results = [b["result"] for b in batches]
    reports = [r for b in results for r in b["reports"]]
    counts = Counter(b["status"] for b in results)
    info = {k: v for k, v in s.items() if not isinstance(v, list)}
    info.update(
        robot=row["robot"], variant=row["variant"], profile=row["profile"],
        calls=len(results), failed_calls=counts["failed"], interrupted_calls=counts["interrupted"],
        source_bytes=sum(len(b["source"].encode("utf-8")) for b in batches),
        command_passes=sum(r["status"] == "succeeded" for r in reports),
        command_count=len(reports),
    )
    if s["task"] == "push":
        info["contact_pass"] = bool(s["passed"] and not s["started_in_goal"] and s["hand_contact_ticks"])
    if row["variant"] in ("motions", "portable", "fingers"):
        # Never count a missing tail of a stopped batch as a successful motion.
        expected = {"portable": 11, "fingers": 13,
                    "motions": 15 if row["robot"] == "h1hand" else 11}[row["variant"]]
        first = results[0]
        info["routine_pass"] = (s["passed"] and first["status"] == "succeeded"
                                and len(first["reports"]) == expected)
    return info


def summary(group):
    rows = [describe(r) for r in group]
    first = rows[0]
    n = len(rows)
    k = sum(r["passed"] for r in rows)
    lo, hi = wilson(k, n)
    data = {key: first[key] for key in ("robot", "task", "variant", "profile")}
    data.update(
        n=n, passed=k, pass_pct=round(100 * k / n, 1), ci95_low=lo, ci95_high=hi,
        mean_return=round(mean(r["episode_return"] for r in rows), 2),
        mean_calls=round(mean(r["calls"] for r in rows), 2),
        mean_source_bytes=round(mean(r["source_bytes"] for r in rows), 2),
        failed_calls=sum(r["failed_calls"] for r in rows),
        interrupted_calls=sum(r["interrupted_calls"] for r in rows),
        low_head=sum(r["low_head"] for r in rows),
    )
    if first["task"] == "reach":
        data.update(
            mean_inside_pct=round(100 * mean(r["within_5cm_ticks"] / r["ticks"] for r in rows), 2),
            mean_longest_ms=round(20 * mean(r["longest_5cm_ticks"] for r in rows), 1),
            final_under_5cm=sum(r["final_m"] < 0.05 for r in rows),
        )
    if first["task"] == "push":
        data.update(
            drops=sum(r["dropped"] for r in rows),
            started_in_goal=sum(r["started_in_goal"] for r in rows),
            contact_passes=sum(r["contact_pass"] for r in rows),
            not_in_goal=sum(not r["started_in_goal"] for r in rows),
            mean_best_mm=round(1000 * mean(r["best_m"] for r in rows), 2),
        )
    if "routine_pass" in first:
        data["routine_passes"] = sum(r["routine_pass"] for r in rows)
        for op, scale, unit in (("move", 1000, "mm"), ("curl", 100, "pp")):
            errors = sorted(report["error"] * scale for r in group
                            for report in r["batches"][0]["result"]["reports"]
                            if report["action"]["op"] == op)
            if errors:
                data[op + "_count"] = len(errors)
                data[f"{op}_mean_{unit}"] = round(mean(errors), 3)
                data[f"{op}_p95_{unit}"] = round(errors[math.ceil(0.95 * len(errors)) - 1], 3)
    return data


def write_csv(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def analyze(folder):
    records = read(folder)
    groups, by_task = defaultdict(list), defaultdict(list)
    for row in records:
        key = (row["robot"], row["stats"]["task"], row["variant"])
        groups[key].append(row)
        if key not in by_task[key[:2]]:
            by_task[key[:2]].append(key)
    stats = [summary(group) for group in groups.values()]
    diffs = []
    for (robot, task), variants in by_task.items():
        for prev, nxt in zip(variants, variants[1:]):
            paired = [{r["stats"]["seed"]: r["stats"] for r in groups[v]} for v in (prev, nxt)]
            a, b = paired
            gains = sum(not a[i]["passed"] and b[i]["passed"] for i in a)
            losses = sum(a[i]["passed"] and not b[i]["passed"] for i in a)
            diffs.append(dict(robot=robot, task=task, baseline=prev[-1], candidate=nxt[-1],
                              n=len(a), gains=gains, losses=losses,
                              delta_pp=round(100 * (gains - losses) / len(a), 2),
                              delta_return=round(mean(b[i]["episode_return"] - a[i]["episode_return"]
                                                      for i in a), 2)))
    write_csv(folder / "episodes.csv", list(map(describe, records)))
    write_csv(folder / "summary.csv", stats)
    if diffs:
        write_csv(folder / "paired.csv", diffs)
    elif (folder / "paired.csv").is_file():
        (folder / "paired.csv").unlink()
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    for case in analyze(parser.parse_args().folder):
        print(case["robot"], case["task"], case["variant"], case["passed"], "/", case["n"])
