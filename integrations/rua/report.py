"""Build or audit the RUA evidence tables. Python standard library only."""

import argparse
import csv
import gzip
import io
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parents[2] / "results/rua"
SIDES = ("left", "right")
FAMILIES = ("single", "pair", "offset", "changed")
REVISIONS = {
    "initial": ("explicit",),
    "examples": ("examples",),
    "dots": ("short", "offset"),
    "lines": ("short", "offset"),
    "holdout": ("examples", "short", "offset"),
}


def read(path):
    with gzip.open(path, "rt", encoding="utf-8") as data:
        yield from map(json.loads, data)


def require(test, reason):
    if not test:
        raise ValueError(reason)


def seeds(stage):
    return range(100, 180) if stage == "holdout" else range(24)


def pack(folder, stage, sources):
    """Join complete per-seed records without filtering failed episodes."""
    filename = folder / (stage+".jsonl.gz")
    if filename.exists():
        raise FileExistsError(filename)
    content = bytearray()
    for seed in seeds(stage):
        for variant in REVISIONS[stage]:
            path = sources / f"{variant}-{seed:04d}.json.gz"
            with gzip.open(path, "rt") as f:
                row = json.load(f)
            require((row["seed"], row["variant"]) == (seed, variant), f"Wrong record: {path}")
            content.extend((json.dumps(row, separators=(",", ":"), allow_nan=False)+"\n").encode())
    filename.write_bytes(gzip.compress(bytes(content), mtime=0))


def score(row, step, moved):
    positions = row["final_points" if moved else "points"]
    result = {}
    for side in SIDES:
        goal = row["initial"][side]["position_m"]
        fraction = row["initial"][side]["fraction"]
        if side in row["goals"]:
            request = row["goals"][side]
            goal = [x+d/1000 for x, d in zip(positions[request["ref"]], request["offset_mm"])]
            fraction = request["percent"]/100
        actual = step["after"][side]
        mm = math.dist(goal, actual["position_m"])*1000
        pp = abs(fraction-actual["fraction"])*100
        result[side] = dict(mm=mm, pp=pp, ok=mm <= 15 and pp <= 8)
    passed = all(x["ok"] for x in result.values()) and (row["family"] != "changed" or moved)
    return dict(passed=passed, errors=result)


def verify(row):
    seed = row["seed"]
    require(row["family"] == FAMILIES[seed % 4], "Unexpected case family")
    require(1 <= len(row["steps"]) <= 3, "Interaction budget exceeded")
    ticks, finished = 0, False
    last = row["initial"]
    for item in row["steps"]:
        require(not finished, "Continuation after success")
        gen = item["generation"]
        require(gen["raw"] == item["source"] and 0 < gen["output_tokens"] <= 144, "Changed source")
        receipt = item["receipt"]
        rejected = receipt["status"] == "rejected"
        if "check" in item:
            require((item["check"]["status"] == "rejected") == rejected, "Preflight mismatch")
        if rejected:
            require(not receipt["reports"] and receipt["elapsed_ms"] == 0 and item["after"] == last,
                    "Motion on rejected program")
        require(receipt["elapsed_ms"] % 40 == 0, "Off-grid elapsed time")
        ticks += receipt["elapsed_ms"]//40
        last = item["after"]
        evaluation = score(row, item, ticks > 0)
        require(evaluation == item["evaluation"], f"Bad measured goal on seed {seed}")
        finished = evaluation["passed"]
    require(finished or len(row["steps"]) == 3, "Stopped before resolving an episode")
    require(row["passed"] == finished and len(row["trace"]) == ticks+1, "Incomplete episode")
    for state in row["trace"]:
        require(len(state) == 2 and all(len(q) == 8 and all(map(math.isfinite, q)) for q in state),
                "Bad joint trace")


def classify(item):
    reply = item["receipt"]
    if reply["status"] == "rejected":
        return reply["error"]["code"]
    if reply["status"] != "succeeded":
        return "motion"
    return "complete" if item["evaluation"]["passed"] else "goal_pending"


def episode(stage, row):
    steps = row["steps"]
    gen = [step["generation"] for step in steps]
    return dict(stage=stage, variant=row["variant"], seed=row["seed"], family=row["family"],
                first_accepted=int(steps[0]["receipt"]["status"] != "rejected"),
                first_pass=int(steps[0]["evaluation"]["passed"]), passed=int(row["passed"]),
                turns=len(steps), repeats=sum(a["source"] == b["source"] for a, b in zip(steps, steps[1:])),
                rejects=sum(s["receipt"]["status"] == "rejected" for s in steps),
                first_tokens=gen[0]["output_tokens"], output_tokens=sum(g["output_tokens"] for g in gen),
                input_tokens=sum(g["input_tokens"] for g in gen),
                generate_s=round(sum(g["seconds"] for g in gen), 4),
                physics_ms=sum(s["receipt"]["elapsed_ms"] for s in steps),
                offset_calls=sum(s["source"].count(".offset_mm(") for s in steps),
                outcomes="/".join(classify(s) for s in steps))


def aggregate(group, case="all"):
    rows = [r for r in group if case in ("all", r["family"])]
    keys = ("first_accepted", "first_pass", "passed", "turns", "repeats", "rejects", "offset_calls")
    means = ("first_tokens", "output_tokens", "input_tokens", "generate_s", "physics_ms")
    return dict(stage=rows[0]["stage"], variant=rows[0]["variant"], family=case, episodes=len(rows),
                **{key: sum(r[key] for r in rows) for key in keys},
                **{"mean_"+key: round(statistics.mean(r[key] for r in rows), 5) for key in means},
                median_generate_s=round(statistics.median(r["generate_s"] for r in rows), 4))


def compare(base, other):
    require([r["seed"] for r in base] == [r["seed"] for r in other], "Broken pairing")
    matrix = Counter((a["passed"], b["passed"]) for a, b in zip(base, other))
    improved, regressed = matrix[0, 1], matrix[1, 0]
    n = improved+regressed
    exact = min(1, 2*sum(math.comb(n, i) for i in range(min(improved, regressed)+1))/2**n)
    totals = {}
    for key in ("output_tokens", "input_tokens", "turns", "generate_s", "physics_ms"):
        total = sum(r[key] for r in base)
        totals[key] = round(1-sum(r[key] for r in other)/total, 6) if total else None
    return dict(base=base[0]["variant"], candidate=other[0]["variant"], episodes=len(base),
                both_pass=matrix[1, 1], both_fail=matrix[0, 0], gained=improved, lost=regressed,
                paired_exact_two_sided=exact, relative_reduction=totals,
                changed_seeds=[a["seed"] for a, b in zip(base, other) if a["passed"] != b["passed"]])


def table(rows):
    data = io.StringIO()
    writer = csv.DictWriter(data, fieldnames=rows[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return data.getvalue()


def audit(folder, write=False, stages=REVISIONS):
    groups, cases = defaultdict(list), {}
    episodes = []
    for stage in stages:
        rows = list(read(folder / (stage+".jsonl.gz")))
        keys = [(s, v) for s in seeds(stage) for v in REVISIONS[stage]]
        require([(r["seed"], r["variant"]) for r in rows] == keys, f"Missing or reordered {stage}")
        for row in rows:
            verify(row)
            key = row["seed"]
            initial = [row[k] for k in ("revision", "model", "instruction", "goals", "colors", "points", "initial")]
            initial.append(row["steps"][0]["rgb_sha256"])
            require(cases.setdefault(key, initial) == initial, f"Unpaired inputs on seed {key}")
            summary = episode(stage, row)
            groups[stage, row["variant"]].append(summary)
            episodes.append(summary)
    summary = [aggregate(group, family) for group in groups.values() for family in ("all", *FAMILIES)]
    output = {"episodes.csv": table(episodes), "summary.csv": table(summary)}
    if "holdout" in stages:
        pairs = [compare(groups["holdout", a], groups["holdout", b])
                 for a, b in [("examples", "offset"), ("examples", "short"), ("short", "offset")]]
        output["paired.json"] = json.dumps(pairs, indent=2, allow_nan=False)+"\n"
    for name, content in output.items():
        path = folder/name
        if write:
            with path.open("x", encoding="utf-8") as stream:
                stream.write(content)
        else:
            require(path.read_text(encoding="utf-8") == content, "Table mismatch: "+name)
    print(table([row for row in summary if row["family"] == "all"]), end="")
    print(f"Verified {len(episodes)} episodes and {sum(e['turns'] for e in episodes)} generations.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=HERE)
    p.add_argument("--pack", nargs=2, metavar=("STAGE", "DIRECTORY"))
    p.add_argument("--write", action="store_true", help="Create new tables without replacing existing ones")
    p.add_argument("--holdout-only", action="store_true", help="Rebuild only the frozen comparison in a new folder")
    args = p.parse_args()
    if args.pack:
        args.root.mkdir(exist_ok=True, parents=True)
        pack(args.root, args.pack[0], Path(args.pack[1]))
    else:
        audit(args.root, args.write, ("holdout",) if args.holdout_only else REVISIONS)
