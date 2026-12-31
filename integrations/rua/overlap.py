"""Check a failed interleaved study against an independent, completed repeat. Read only."""

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from . import inventory, records
from .contact.mcp_traces import normalize
from .report import HERE, require
from .rsi import fingerprint


def _fields(pairs):
    # Sort before assigning snapshot aliases so JSON object key order is immaterial.
    fields = dict(pairs)
    require(len(fields) == len(pairs), "Duplicate JSON field")
    return dict(sorted(fields.items()))


def _files(folder, status):
    sidecar = folder.with_name(folder.name+".status")
    require(folder.is_dir() and sidecar.read_text().strip() == status, "Unexpected interleave exit state")
    rows, images = set(), set()
    for p in folder.rglob("*"):
        require(not p.is_symlink(), "Use the original files in separate result folders")
        if p.is_dir():
            continue
        relative = p.relative_to(folder)
        if p.suffix == ".json":
            rows.add(relative)
        elif p.suffix == ".png" and relative.parent == Path("images"):
            images.add(relative)
        else:
            raise ValueError(f"Unexpected raw output {relative}")
    require(rows, "No complete records to compare")
    return rows, images


def _load(path, images):
    row = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_fields)
    require(isinstance(row, dict) and isinstance(row.get("turns"), list), "Expected one raw episode per file")
    for turn in row["turns"]:
        if turn.get("rgb") is not None:
            name = turn["rgb"]
            require(isinstance(name, str) and Path("images", name+".png") in images,
                    f"Missing image referenced by {path.name}")
    return row


def _comparable(row):
    for turn in row["turns"]:
        elapsed = turn["generation"].pop("seconds", None)
        require(type(elapsed) in (float, int) and math.isfinite(elapsed) and elapsed >= 0, "Bad inference time")
    return fingerprint(normalize(row))


def compare(interrupted, repeated, expected, archive):
    """Require the whole repeat to match the archive, then compare the interrupted subset."""
    a, b = interrupted.resolve(strict=True), repeated.resolve(strict=True)
    require(a != b and a not in b.parents and b not in a.parents, "Choose two separate runs")
    old, old_images = _files(a, "1")
    new, new_images = _files(b, "0")
    require(len(new) == expected and old <= new, "Incomplete repeat or missing episode")
    require(old_images <= new_images, "Missing image from the interrupted run")
    # Include inference time, exact snapshot IDs and multiplicity in the archive check.
    packed = Counter(fingerprint(row) for row in archive)
    require(packed == Counter(fingerprint(_load(b/p, new_images)) for p in new),
            "Repeat differs from the packed records")
    calls = 0
    for path in sorted(old):
        row = _load(a/path, old_images)
        calls += len(row["turns"])
        require(_comparable(row) == _comparable(_load(b/path, new_images)), f"Changed episode {path}")
    # Also check images already written when the next generation was interrupted.
    for path in sorted(old_images):
        require((a/path).read_bytes() == (b/path).read_bytes(), f"Changed image {path}")
    return dict(repeated=len(new), matched=len(old), matched_calls=calls, matched_images=len(old_images))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("study", choices=[name for name in records.STUDIES if name != "push"])
    p.add_argument("interrupted", type=Path)
    p.add_argument("repeated", type=Path)
    p.add_argument("--root", type=Path, default=HERE, help="results/rua directory for the completed repeat")
    args = p.parse_args()
    expected = int(inventory.plan()[args.study]["episodes"])
    archive = (row for *_, row in records.cases(args.study, args.root))
    print(json.dumps(dict(study=args.study, **compare(args.interrupted, args.repeated, expected, archive))))


if __name__ == "__main__":
    main()
