"""Measure how often two presentations of the same choices both solve the same physical reset."""

import argparse
import hashlib
import json
from collections import defaultdict
from typing import NamedTuple

from . import records, scorecard
from .report import HERE, require, table
from .rsi import fingerprint
from .switch.signature_study import decision
from .tabletop.completion import completion

# Fixed pairs only. Reversal can affect the request, responses and every subsequent observation.
PAIRS = {
    "hands": (("parked", "reverse"),),
    "layout": (("parked", "reverse"), ("lines", "lines_reverse"), ("paths", "paths_reverse")),
    "paced": (("separate_scans", "separate_back"), ("rescan", "rescan_back"),
              ("early_separate_scans", "early_separate_back"), ("early_rescan", "early_rescan_back")),
    "signatures": (("rule_list", "rule_list_back"), ("rule_fields", "rule_fields_back")),
    "recall": (("copy_channels", "reverse_channels"),),
    "rows": (("map_rows", "map_rows_back"),),
    "frames": (("map_rows", "map_rows_back"), ("per_frame", "per_frame_back")),
    "remap": (("chosen", "flipped"),),
    "selection": (("indexed", "reverse"),),
    "patterns": (("named", "reordered"),),
    "bindings": (("named", "reordered"), ("described", "backwards")),
    "spelling": (("semantic", "opposite"),),
    "prefixes": (("semantic", "opposite"), ("renamed", "renamed_back"), ("short", "short_back"),
                 ("revised", "revised_back")),
    "updates": (("tail", "tail_back"), ("resume", "resume_back")),
    "reselect": (("chosen", "flipped"),),
}
# Some development controls were archived with an earlier experiment. Never merge those across runs.
LOCAL = {"layout": PAIRS["layout"][1:], "frames": PAIRS["frames"][1:], "remap": (), "reselect": ()}


class Trial(NamedTuple):
    opening: str
    eligible: bool
    passed: bool
    strict: bool
    incident: bool


def criterion(study):
    if study == "signatures":
        return "strict_exact_rule"
    if study == "reselect":
        return "strict_wait"
    return "clean_wait" if study in records.TABLETOP else "strict"


def observed(study, row):
    scored = scorecard.assess(study, row)
    passed = scored.primary
    if study == "signatures":
        passed = scored.strict and decision(row)["exact_rule"]
    if study == "reselect":
        passed = bool(completion(row)["strict_wait"])
    first = row["turns"][0]
    tree = dict(first["tree"], snapshot=None)
    opening = fingerprint((row["instruction"], tree, first["rgb"]))
    return Trial(opening, scored.eligible, passed, scored.strict, scored.incident)


def register(groups, study, method, context, language, key, row):
    """Preserve branch identities when the same physical reset appears under several tasks."""
    bucket = "all" if study in records.SHARED else context
    part = context if study in records.SHARED else str(key).split("/")[-1]
    data = groups.setdefault((bucket, language), {}).setdefault(method, {})
    identity = row["seed"], part
    require(identity not in data, "Duplicate trial in order comparison")
    data[identity] = observed(study, row)


def collect(study, root, dev, pairs):
    methods = {name for pair in pairs for name in pair}
    groups = {}
    for method, context, language, key, row in records.cases(study, root, development=dev):
        if method in methods:
            register(groups, study, method, context, language, key, row)
    require(groups and all(arms.keys() == methods for arms in groups.values()),
            f"Incomplete display orders in {study}")
    return groups


def evaluate(left, right, alternatives):
    require(left and left.keys() == right.keys(), "Unpaired display orders")
    cases = defaultdict(list)
    for key in sorted(left):
        a, b = left[key], right[key]
        require(a.opening == b.opening and a.eligible == b.eligible,
                "Changed instruction, initial observation, pixels or eligibility")
        require(all(not x.passed or x.strict for x in (a, b)), "A primary pass must also pass physically")
        cases[key[0]].append((a, b))
    sets = {name: [] for name in ("both", "forward_only", "reverse_only", "neither", "excluded",
                                  "strict_both", "incident_either")}
    changed = 0
    for seed, trials in cases.items():
        require(len(trials) == alternatives and len({a.eligible for a, _ in trials}) == 1, "Incomplete reset")
        if not trials[0][0].eligible:
            sets["excluded"].append(seed)
            continue
        forward = all(a.passed for a, _ in trials)
        reverse = all(b.passed for _, b in trials)
        if forward:
            status = "both" if reverse else "forward_only"
        else:
            status = "reverse_only" if reverse else "neither"
        sets[status].append(seed)
        if all(a.strict and b.strict for a, b in trials):
            sets["strict_both"].append(seed)
        if any(a.incident or b.incident for a, b in trials):
            sets["incident_either"].append(seed)
        changed += sum(a.passed != b.passed for a, b in trials)
    eligible = len(cases)-len(sets["excluded"])
    require(eligible and set(sets["both"]).issubset(sets["strict_both"]), "Invalid complete-reset totals")
    counts = {key: len(ids) for key, ids in sets.items()}
    return dict(resets=eligible, alternatives=alternatives, forward=counts["both"]+counts["forward_only"],
                reverse=counts["both"]+counts["reverse_only"], **counts, changed_trials=changed), sets


def build(studies, root=HERE, *, development=False):
    rows, evidence = [], []
    for study in studies:
        pairs = LOCAL.get(study, PAIRS[study]) if development else PAIRS[study]
        if not pairs:
            continue
        for (context, lang), group in collect(study, root, development, pairs).items():
            for a, b in pairs:
                labels = dict(study=study, context=context, language=lang, original=a, reversed=b,
                              requires=criterion(study))
                counts, sets = evaluate(group[a], group[b], records.repetitions(study))
                rows.append(dict(**labels, **counts))
                evidence.append(dict(**labels, **sets))
    require(rows, "No paired orders in this split")
    sheet = table(rows)
    ledger = dict(csv_sha256=hashlib.sha256(sheet.encode()).hexdigest(),
                  split="development" if development else "confirmation", pairs=evidence)
    return sheet, json.dumps(ledger, indent=2, ensure_ascii=False, allow_nan=False)+"\n"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--studies", choices=PAIRS, nargs="+", default=list(PAIRS))
    p.add_argument("--development", action="store_true")
    actions = p.add_mutually_exclusive_group()
    actions.add_argument("--write", action="store_true")
    actions.add_argument("--check", action="store_true")
    args = p.parse_args()
    if len(set(args.studies)) != len(args.studies):
        p.error("Specify each study once")
    if (args.write or args.check) and (args.development or args.studies != list(PAIRS)):
        p.error("The saved report includes all paired confirmations")
    sheet, ledger = build(args.studies, development=args.development)
    for ext, content in (("csv", sheet), ("json", ledger)):
        path = HERE/("orders."+ext)
        if args.write:
            with path.open("x", encoding="utf-8") as f:
                f.write(content)
        if args.check:
            require(path.read_text(encoding="utf-8") == content, "Changed order evidence")
    print(sheet, end="")


if __name__ == "__main__":
    main()
