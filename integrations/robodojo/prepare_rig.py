"""Pair generated programs with initial joints from the matching public demonstrations."""

import argparse
import gzip
import json
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from .policy.RCL.features import HORIZON, SIDES
from .policy.RCL.prepare import DATA, obtain, split

ROOT = Path(__file__).resolve().parent
INPUTS = json.loads((ROOT / "rig_assets.json").read_text())


def store_initial(inputs, dest):
    """Keep just the initial measurements required to recompile and replay each program."""
    with gzip.GzipFile(filename=str(dest), mode="xb", mtime=0) as out:
        for line in inputs.read_text().splitlines():
            row = json.loads(line)
            start = {k: row[k] for k in ("episode", "frame", "observed", "joint")}
            out.write((json.dumps(start, allow_nan=False, separators=(",", ":"))+"\n").encode())


def prepare(args):
    paths = []
    for path, sha in INPUTS.items():
        f = obtain(args.raw, path, sha, args.download)
        if path.endswith(".parquet"):
            paths.append(f)
    cols = ["episode_index", "frame_index", "task_index", "observation.state"]
    table = pq.read_table(paths, columns=cols)
    episodes = table["episode_index"].to_numpy()
    edges = np.concatenate(([0], np.flatnonzero(np.diff(episodes))+1, [len(table)]))
    frames = table["frame_index"].to_numpy()
    if (len(edges) != len(DATA["videos"])+1 or not np.array_equal(frames+edges[episodes], np.arange(len(table)))
            or not np.array_equal(episodes//100, table["task_index"].to_numpy())):
        raise ValueError("Unexpected joint table layout")
    joints = table["observation.state"].combine_chunks().values.to_numpy().reshape(len(table), len(SIDES), -1)
    with gzip.open(args.programs, "rt") as stream:
        records = [json.loads(line) for line in stream]
    ids = [r["episode"] for r in records]
    if ids != [i for i in range(len(edges)-1) if split(i) == args.split]:
        raise ValueError("Missing or duplicate trial")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x") as out:
        for r in records:
            i, frame = r["episode"], r["frame"]
            windows = (edges[i+1]-edges[i])//HORIZON
            if frame != (windows//2)*HORIZON:
                raise ValueError(f"Unexpected midpoint for demo {i}")
            start = joints[edges[i]+frame]
            with np.load(args.data / f"{i:04d}.npz", allow_pickle=False) as cache:
                if len(cache["start"]) != windows:
                    raise ValueError(f"Unpaired arrays on episode {i}")
                r["observed"] = cache["start"][frame//HORIZON].tolist()
            r["joint"] = start.tolist()
            print(json.dumps(r, separators=(",", ":")), file=out)
    if args.initial:
        store_initial(args.out, args.initial)
    print(f"{len(records)} aligned starting states for the {args.split} partition")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for field in ("raw", "data", "programs", "out"):
        p.add_argument("--"+field, type=Path, required=True)
    p.add_argument("--split", choices=["test", "validation"], default="test")
    p.add_argument("--initial", type=Path, help="Optionally write compressed starting measurements")
    p.add_argument("--download", action="store_true")
    prepare(p.parse_args())
