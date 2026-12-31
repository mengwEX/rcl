"""Which accepted corrections could a destinations-only client admit? Development records only."""

import argparse
from pathlib import Path

from rcl import RCLError, macro

from .. import reconsider
from ..contact import review
from ..report import read, require, table
from ..rsi import read_json
from . import patterns, shared, transfers
from .calibration import ROOT


def scope(original, corrected, tree, library):
    try:
        changes = macro.destination_changes(original, corrected, tree, library=library, tags=True)
    except RCLError as exc:
        return exc.detail["code"]
    return "destinations" if changes else "unchanged"


def inspect(groups):
    library = patterns.library("named")
    keys, details, counts = [], [], []
    for method, rows in groups.items():
        events = []
        for row in rows:
            turns = row["turns"]
            repairs = [i for i, t in enumerate(turns) if "repair_fields" in t["result"]]
            if not repairs:
                continue
            require(repairs == [1] and reconsider.eligible(turns[0]) and turns[0]["tree"] == turns[1]["tree"],
                    "Expected one retry at the original observation")
            a, b = turns[:2]
            result = b["result"]
            original, candidate = a["generation"]["raw"], result.get("repair_source")
            moved = bool(result["legs"])
            require(moved == bool(candidate) and moved == (result["status"] == "succeeded"),
                    "Partial dispatch needs separate accounting")
            if moved:
                require(row["outcome"]["lifts"], "No measured pickup")
            decision = scope(original, candidate, b["tree"], library) if moved else "rejected"
            events.append(dict(method=method, seed=row["seed"], task=row["task"], original=original,
                               reply=b["generation"]["raw"], candidate=candidate, decision=decision,
                               moved=int(moved), strict=int(row["outcome"]["strict"])))
        keys.append([(e["seed"], e["task"], e["original"]) for e in events])
        details.extend(events)
        started = [e for e in events if e["moved"]]
        stopped = [e for e in started if e["decision"] != "destinations"]
        counts.append(dict(method=method, offered=len(events), moved=len(started),
                           strict_after_motion=sum(e["strict"] for e in started),
                           blocked_failed=sum(1-e["strict"] for e in stopped),
                           blocked_passed=sum(e["strict"] for e in stopped),
                           retained=len(started)-len(stopped),
                           retained_passed=sum(e["strict"] for e in started if e["decision"] == "destinations")))
    require(keys[0] and keys[0] == keys[1], "Different rejected proposals between conditions")
    return table(counts), table(details)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    root = args.root
    groups = review.collect(read(root/"reselect-development.jsonl.gz"))
    baseline = review.collect(read(root/"prefixes-development.jsonl.gz"))["semantic"]
    require(review.digest({"semantic": baseline, **groups}) == read_json(root/"reselect-policy.json")["records"],
            "Unverified development rows")
    require(tuple(groups) == reconsider.METHODS, "Missing correction method")
    for method, rows in groups.items():
        require([(r["seed"], r["task"]) for r in rows] ==
                [(seed, task) for seed in shared.DEVELOP for task in shared.TASKS], "Incomplete development set")
        for row in rows:
            if any("repair_fields" in t["result"] for t in row["turns"]):
                transfers.audit(row, row["task"], row["seed"], method, True, shared=True)
    summary, cases = inspect(groups)
    for name, text in (("retarget.csv", summary), ("retarget-cases.csv", cases)):
        path = root/name
        if args.write:
            path.write_text(text, encoding="utf-8")
        require(path.read_text(encoding="utf-8") == text, "Changed correction scope data")
    print(summary, end="")


if __name__ == "__main__":
    main()
