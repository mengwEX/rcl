"""Count distinct recorded RUA inputs independently of simulator seeds, programs and task scores."""

import argparse
import re
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

from . import inventory, records
from .contact.inference import checkpoint
from .report import HERE, require, table

DEV = tuple(name for name in records.STUDIES if name != "approach")


class Trace(NamedTuple):
    instruction: str
    inputs: tuple
    replies: tuple


def trace(row):
    require(row["operator"] == checkpoint() and row["turns"], "Unexpected operator or empty history")
    inputs, replies = [], []
    for turn in row["turns"]:
        role = turn.get("role", turn.get("role_sha256"))
        user, rgb = turn["user_sha256"], turn["rgb"]
        for digest in (user, rgb) if role is None else (role, user, rgb):
            require(isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest), "Invalid input digest")
        inputs.append((role, user, rgb))
        replies.append(turn["generation"]["raw"])
    return Trace(row["instruction"], tuple(inputs), tuple(replies))


def complete(item):
    return all(role is not None for role, _, _ in item.inputs)


class Development:
    """Compare against all live discovery archives, including controls reused across studies."""

    def __init__(self, rows):
        self.requests = {r.instruction for r in rows}
        self.views = {r.inputs[0][1:] for r in rows}
        self.starts = {r.inputs[0] for r in rows if r.inputs[0][0] is not None}
        self.paths = {r.inputs for r in rows if complete(r)}


def summary(study, trials, development=None):
    require(trials, "No trials")
    responses = defaultdict(set)
    for r in trials:
        for view, raw in zip(r.inputs, r.replies):
            if view[0] is not None:
                responses[view].add(raw)
    starts = [r.inputs[0] for r in trials if r.inputs[0][0] is not None]
    paths = [r.inputs for r in trials if complete(r)]
    return dict(study=study, episodes=len(trials), requests=len({r.instruction for r in trials}),
                opening_images=len({r.inputs[0][2] for r in trials}),
                opening_views=len({r.inputs[0][1:] for r in trials}), known_openings=len(starts),
                distinct_openings=len(set(starts)), known_paths=len(paths), distinct_paths=len(set(paths)),
                calls=sum(len(r.inputs) for r in trials),
                known_calls=sum(v[0] is not None for r in trials for v in r.inputs),
                distinct_calls=len(responses), inconsistent_replies=sum(len(v) > 1 for v in responses.values()),
                request_seen=sum(r.instruction in development.requests for r in trials) if development else "",
                view_seen=sum(r.inputs[0][1:] in development.views for r in trials) if development else "",
                opening_seen=sum(s in development.starts for s in starts) if development else "",
                path_seen=sum(p in development.paths for p in paths) if development else "")


def scan(studies, root, development):
    rows = {}
    for study in studies:
        bucket = {}
        for m, c, lang, case, row in records.cases(study, root, development=development):
            identity = (m, c, lang, case)
            require(identity not in bucket, "Duplicate episode in input comparison")
            bucket[identity] = trace(row)
        rows[study] = list(bucket.values())
    return rows


def build(studies, root=HERE, *, development=False):
    discovery = scan(DEV, root, True)
    samples = [r for group in discovery.values() for r in group]
    if development:
        return [summary(s, data) for s, data in discovery.items()]+[summary("development", samples)]
    index = Development(samples)
    entries = inventory.plan()
    confirmations = scan(studies, root, False)
    for s, trials in confirmations.items():
        require(len(trials) == int(entries[s]["episodes"]), f"Incomplete archive for {s}")
    rows = [summary(s, data, index) for s, data in confirmations.items()]
    return rows+[summary("combined", [r for data in confirmations.values() for r in data], index)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--studies", choices=records.STUDIES, nargs="+")
    parser.add_argument("--root", type=Path, default=HERE)
    parser.add_argument("--development", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.studies and (args.development or args.write or args.check or len(set(args.studies)) != len(args.studies)):
        parser.error("Subsets are for inspecting distinct confirmation studies")
    rows = build(args.studies or records.STUDIES, args.root, development=args.development)
    content = table(rows)
    path = args.root/("inputs-development.csv" if args.development else "inputs.csv")
    if args.write:
        with path.open("x", encoding="utf-8", newline="") as f:
            f.write(content)
    if args.check:
        require(path.read_text(encoding="utf-8") == content, "Input comparison changed")
    print(content, end="")


if __name__ == "__main__":
    main()
