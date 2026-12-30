"""Infer slot preferences only from prior successful movements and measured tags."""

import argparse
from collections import Counter
from pathlib import Path

from rcl import macro, routine

from ..contact import review
from ..report import read, require
from ..rsi import fingerprint, read_json, save
from . import lessons, patterns
from .calibration import ROOT

PREFERENCES = Path(__file__).with_name("preferences.json")


def relation(points, destination, variables):
    """One positive tag match or an explicitly untagged destination. No ID heuristics."""
    tags = points[destination].get("tags")
    if not tags:
        return "unlabeled"
    matches = [var for var, load in variables.items() if len(tags) == 1 and points[load].get("tags") == tags]
    return matches[0] if len(matches) == 1 else None


def learn(samples):
    """Require unanimity and at least two historical bindings per free slot."""
    result = {}
    for name, rows in samples.items():
        result[name] = {}
        for slot in rows[0]:
            votes = Counter(row[slot] for row in rows)
            if len(votes) == 1 and len(rows) >= 2 and None not in votes:
                result[name][slot] = next(iter(votes))
    return result


def derive(root):
    from . import lesson_study
    registered = lesson_study.reference(root)["attributes"]
    programs = review.collect(read(root/"script-development.jsonl.gz"))["moves"]
    library = patterns.library("named")
    examples, sources = lessons.derive(programs, registered)
    require(list(library.values()) == examples, "Unexpected pattern library")
    scans = {r["seed"]: r["turns"][0] for r in registered}
    by_seed = {r["seed"]: r["turns"][0] for r in programs}
    samples = {k: [] for k in library}
    records = []
    for source in sources:
        spec = dict(order=source["order"], targets=source["targets"])
        if spec not in examples:
            continue
        name = list(library)[examples.index(spec)]
        form = macro.pattern(spec)
        seed = source["seed"]
        original, measured = by_seed[seed], scans[seed]
        actual = routine.extract(original["generation"]["raw"], original["tree"])
        keys = dict(zip(form.objects, actual["objects"]))
        points = measured["tree"]["scene"]["objects"]
        facts = {}
        for var, dest in zip(form.targets, actual["targets"]):
            if var in form.slots:
                rule = relation(points, dest, keys)
                facts[var] = rule if facts.get(var, rule) == rule else None
        samples[name].append(facts)
        records.append(dict(seed=seed, name=name, facts=facts, frame=measured["rgb"]))
    return dict(library=fingerprint(library), examples=records, preferences=learn(samples))


def audit(root):
    data = derive(root)
    require(read_json(PREFERENCES) == data["preferences"] and read_json(root/"relations.json") == data,
            "Historical relations changed")
    print("Relations", len(data["examples"]), data["preferences"])
    return data


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("learn", "audit"))
    p.add_argument("--root", type=Path, default=ROOT)
    args = p.parse_args()
    if args.mode == "learn":
        data = derive(args.root)
        save(PREFERENCES, data["preferences"])
        save(args.root/"relations.json", data)
    audit(args.root)


if __name__ == "__main__":
    main()
