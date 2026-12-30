"""Mine development failures and check that a parser change preserved old meanings."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from rcl import compile_rcl

from .report import HERE, classify, read, require, verify


def outcomes(rows):
    steps = [s for r in rows for s in r["steps"]]
    return dict(episodes=len(rows), passed=sum(r["passed"] for r in rows), turns=len(steps),
                copied_calls=sum(".calls." in s["source"] for s in steps),
                outcomes=dict(sorted(Counter(classify(s) for s in steps).items())),
                unchanged_retry=sum(a["source"] == b["source"] for r in rows
                                    for a, b in zip(r["steps"], r["steps"][1:])))


def key(row):
    return row["seed"], row["variant"]


def same_generation(a, b):
    for field in ("initial", "points", "colors", "goals", "instruction", "revision", "model", "family"):
        require(a[field] == b[field], f"Different {field} on {key(a)}")
    for field in ("rgb_sha256", "observation", "source"):
        require(a["steps"][0][field] == b["steps"][0][field], f"First {field} changed on {key(a)}")


def compare_parser(before, after):
    """A parser-only claim requires paired, byte-identical first responses."""
    require(len(before) == len(after) > 0, "Missing comparison rows")
    old, new = ({key(r): r for r in rows} for rows in (before, after))
    require(len(old) == len(new) == len(before) and old.keys() == new.keys(), "Duplicate or unpaired trial")
    changes = []
    kept = rejected = gained = lost = 0
    for k in sorted(old):
        a, b = old[k], new[k]
        same_generation(a, b)
        x, y = a["steps"][0], b["steps"][0]
        was, now = (s["check"]["status"] == "valid" for s in (x, y))
        if was:
            require(now, f"New rejection on {k}")
            require(compile_rcl(x["check"]["canonical"]) == compile_rcl(y["check"]["canonical"]),
                    f"Existing meaning changed on {k}")
            require(x["after"] == y["after"] and x["evaluation"] == y["evaluation"],
                    f"Existing physical result changed on {k}")
            kept += 1
        elif now:
            changes.append(dict(seed=k[0], variant=k[1], before=classify(x), after=classify(y),
                                source_sha256=hashlib.sha256(x["source"].encode()).hexdigest(),
                                source=x["source"]))
        else:
            rejected += 1
        gained += int(b["passed"] and not a["passed"])
        lost += int(a["passed"] and not b["passed"])
    return dict(pairs=len(before), preserved=kept, still_rejected=rejected,
                newly_valid=len(changes), newly_passing_first=sum(c["after"] == "complete" for c in changes),
                episodes_gained=gained, episodes_lost=lost, changes=changes)


def development(root):
    records = {}
    for stage in ("initial", "examples", "dots", "lines"):
        rows = list(read(root / (stage+".jsonl.gz")))
        for r in rows:
            verify(r)
        records[stage] = rows
    report = {name: outcomes(rows) for name, rows in records.items()}
    report["parser"] = compare_parser(records["dots"], records["lines"])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=HERE)
    parser.add_argument("--pair", nargs=2, type=Path, metavar=("BEFORE", "AFTER"),
                        help="Compare first-turn parsing on another paired development set")
    parser.add_argument("--write", type=Path, help="Create a new JSON file, including newly accepted sources")
    args = parser.parse_args()
    if args.pair:
        records = [list(read(path)) for path in args.pair]
        for rows in records:
            for r in rows:
                verify(r)
        report = dict(parser=compare_parser(*records))
    else:
        report = development(args.root)
    if args.write:
        with args.write.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, allow_nan=False)
            stream.write("\n")
    else:
        if not args.pair:
            require(json.loads((args.root/"development.json").read_text()) == report, "Regression report changed")
    report["parser"].pop("changes")
    print(json.dumps(report, indent=2))
    if report["parser"]["episodes_lost"]:
        raise SystemExit("Inspect regressions before promoting a candidate")


if __name__ == "__main__":
    main()
