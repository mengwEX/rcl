"""Fetch the pinned upstream model into one XPolicyLab run folder and check every file."""

import argparse
import hashlib
import json
from pathlib import Path

from XPolicyLab.utils.checkpoint_resolver import build_run_dir_name

from .vision import MODEL, REVISION

HERE = Path(__file__).resolve().parent
FILES = json.loads((HERE/"qwen-files.json").read_text())
RUN = build_run_dir_name(dict(bench_name="RoboDojo", ckpt_name="qwen3vl", env_cfg_type="arx_x5",
                              action_type="ee", seed="0"))


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024*1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def verify(folder, partial=False):
    for name, expected in FILES.items():
        path = folder/name
        if partial and not path.exists():
            continue
        if digest(path) != expected:
            raise ValueError(f"Unexpected model artifact: {path}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--out", type=Path, default=HERE/"checkpoints", help="Parent for named run directory")
    group.add_argument("--verify", type=Path, help="Verify this complete model folder offline")
    args = p.parse_args()
    folder = args.verify or args.out/RUN
    if not args.verify:
        from huggingface_hub import snapshot_download
        verify(folder, partial=True)
        if not all((folder/f).exists() for f in FILES):
            snapshot_download(repo_id=MODEL, revision=REVISION, local_dir=folder,
                              allow_patterns=list(FILES), max_workers=3)
    verify(folder)
    print(f"Verified {len(FILES)} files at {folder}")


if __name__ == "__main__":
    main()
