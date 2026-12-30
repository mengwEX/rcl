"""Count live confirmation decisions once, verify reserved seeds and bind the published archives."""

import argparse
import csv
import hashlib
import re
import subprocess
from itertools import groupby
from pathlib import Path

from . import records
from .contact.inference import checkpoint
from .report import HERE, read, require, table
from .rsi import read_json

PLAN = Path(__file__).with_name("experiments.csv")


def plan():
    with PLAN.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    require([r["study"] for r in rows] == list(records.STUDIES), "Missing or duplicate experiment")
    for r in rows:
        require(re.fullmatch("[a-f0-9]{40}", r["commit"]) and int(r["episodes"]) > 0 and
                re.fullmatch(r"integrations\.rua\.(contact|navigation|tabletop|switch)\.[a-z_]+", r["module"])
                and re.fullmatch(r"(?:--[a-z]+)?", r["flag"]), "Invalid source or planned count")
    return {r["study"]: r for r in rows}


def check_sources():
    """Offline, optional Git check. A source export may not contain project history."""
    cwd = PLAN.parents[2]
    for entry in plan().values():
        rev = entry["commit"]
        path = entry["module"].replace(".", "/")+".py"
        subprocess.run(["git", "merge-base", "--is-ancestor", rev, "HEAD"], cwd=cwd, check=True)
        subprocess.run(["git", "cat-file", "-e", f"{rev}:{path}"], cwd=cwd, check=True)


def reserved(study, root=HERE):
    if study == "push":
        from .contact.push_study import TEST
        return set(TEST)
    if study == "approach":
        from .navigation.approach import TEST
        return set(TEST)
    policy = read_json(records.directory(study, root)/(study+"-policy.json"))
    groups = policy.values() if study in ("refined", "workbench") else (policy,)
    seeds = {v[1] if isinstance(v, list) else v for group in groups for v in group["test"]}
    require(seeds and all(type(s) is int for s in seeds), "Missing confirmation seeds")
    return seeds


def ranges(values):
    parts = []
    for _, block in groupby(enumerate(sorted(values)), lambda p: p[1]-p[0]):
        a, *rest = [v for _, v in block]
        parts.append(str(a) if not rest else f"{a}-{rest[-1]}")
    return " ".join(parts)


def disjoint(confirmations, development):
    """Discovery can reuse earlier discovery. Numeric confirmation seeds must be private to one study."""
    seen = set()
    for study, seeds in confirmations.items():
        require(seeds and not seen.intersection(seeds), f"Repeated confirmation seed in {study}")
        seen.update(seeds)
    for study, seeds in development.items():
        require(not seen.intersection(seeds), f"Confirmation seed in {study} development")
    return seen


def discovered(study, root=HERE):
    if study == "approach":
        return set()  # The controller was chosen on mechanical trials. No live development split.
    source = records.directory(study, root)/(study+"-development.jsonl.gz")
    seeds = set()
    for item in read(source):
        if study in records.LEVER:
            seeds.update(r["seed"] for r in item["rows"])
        else:
            row = item.get("row", item.get("record", item))
            seeds.add(row["seed"])
    require(seeds and all(type(s) is int for s in seeds), "Missing development seeds")
    return seeds


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as reader:
        for part in iter(lambda: reader.read(1024*1024), b""):
            h.update(part)
    return h.hexdigest()


def summary(study, entry, seeds, root=HERE):
    seen, ids = set(), set()
    calls = inputs = outputs = 0
    operator = checkpoint()
    for method, context, language, key, row in records.cases(study, root):
        identity = method, context, language, key
        require(identity not in seen and row["operator"] == operator, "Duplicate trial or different operator")
        seen.add(identity)
        ids.add(row["seed"])
        turns = row["turns"]
        require(turns, "Expected a live operator decision")
        calls += len(turns)
        inputs += sum(t["generation"]["input_tokens"] for t in turns)
        outputs += sum(t["generation"]["output_tokens"] for t in turns)
    require(ids == seeds and len(seen) == int(entry["episodes"]), f"Split or episode count drift in {study}")
    archive = records.directory(study, root)/(study+".jsonl.gz")
    return dict(study=study, seeds=len(ids), seed_ranges=ranges(ids), episodes=len(seen), calls=calls,
                input_tokens=inputs, output_tokens=outputs, commit=entry["commit"],
                records=archive.relative_to(root).as_posix(), archive_sha256=digest(archive))


def inventory(studies, root=HERE):
    entries = plan()
    tests = {s: reserved(s, root) for s in studies}
    development = {s: discovered(s, root) for s in studies}
    disjoint(tests, development)
    return [summary(study, entries[study], tests[study], root) for study in studies]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--studies", nargs="+", choices=records.STUDIES, default=records.STUDIES)
    parser.add_argument("--root", type=Path, default=HERE)
    parser.add_argument("--git", action="store_true", help="Also check commits in a full Git checkout")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.git:
        check_sources()
    require(len(set(args.studies)) == len(args.studies), "Choose each study once")
    if (args.write or args.check) and tuple(args.studies) != records.STUDIES:
        parser.error("The saved inventory covers every study")
    rows = inventory(args.studies, args.root)
    output = table(rows)
    path = args.root/"inventory.csv"
    if args.write:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(output)
    elif args.check:
        require(output == path.read_text(encoding="utf-8"), "Inventory changed")
    else:
        print(output)
    print(len(rows), "studies", {k: sum(r[k] for r in rows) for k in
          ("seeds", "episodes", "calls", "input_tokens", "output_tokens")})


if __name__ == "__main__":
    main()
