"""Check which archived corrections would pass a destinations-only restriction. No new moves."""

import argparse
from pathlib import Path

from rcl import RCLError, macro

from .. import reconsider
from ..contact import review
from ..report import read, require, table
from ..rsi import fingerprint, read_json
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
    require(len(keys) == 2 and keys[0] and keys[0] == keys[1], "Different rejected proposals between conditions")
    return table(counts), table(details)


def comparison(root, policy):
    """Post hoc readout of the same check on the two menu orders, with the original decisions."""
    from . import reselect_study
    archive = review.collect(read(root/"reselect.jsonl.gz"))
    ledger = read_json(root/"reselect.json")
    require(tuple(archive) == tuple(policy["arms"]) and ledger["policy"] == fingerprint(policy)
            and review.digest(archive) == ledger["records"], "Changed reselect evidence")
    require(policy["test"] == list(reselect_study.TEST) and
            policy["arms"]["flipped"] == policy["arms"]["chosen"]+"_back", "Different test or correction rules")
    return {name: archive[name] for name in ("chosen", "flipped")}, policy["arms"], reselect_study.TEST


def development(root, policy):
    groups = review.collect(read(root/"reselect-development.jsonl.gz"))
    baseline = review.collect(read(root/"prefixes-development.jsonl.gz"))["semantic"]
    require(review.digest({"semantic": baseline, **groups}) == policy["records"], "Unverified development rows")
    require(tuple(groups) == reconsider.METHODS, "Missing correction method")
    return groups, {k: k for k in groups}, shared.DEVELOP


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--comparison", action="store_true", help="Inspect the original and reversed repair menus")
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    root = args.root
    policy = read_json(root/"reselect-policy.json")
    source = comparison if args.comparison else development
    groups, arms, seeds = source(root, policy)
    for method, rows in groups.items():
        require([(r["seed"], r["task"], r["guide"]) for r in rows] ==
                [(seed, task, arms[method]) for seed in seeds for task in shared.TASKS], "Incomplete correction set")
        for row in rows:
            if any("repair_fields" in t["result"] for t in row["turns"]):
                transfers.audit(row, row["task"], row["seed"], arms[method], True, shared=True)
    summary, cases = inspect(groups)
    stem = "retarget-comparison" if args.comparison else "retarget"
    for name, text in ((stem+".csv", summary), (stem+"-cases.csv", cases)):
        path = root/name
        if args.write:
            path.write_text(text, encoding="utf-8")
        require(path.read_text(encoding="utf-8") == text, "Changed correction scope data")
    print(summary, end="")


if __name__ == "__main__":
    main()
