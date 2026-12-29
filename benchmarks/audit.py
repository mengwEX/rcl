"""Validate published rollouts and tables. Optionally replay every physics tick."""

import argparse
import itertools
import multiprocessing as mp
import os
import tempfile
from pathlib import Path

from .analyze import analyze, read

SUITES = ("holdout", "paths", "portable", "fingers")


def check_tables(folder):
    records = read(folder)
    with tempfile.TemporaryDirectory() as scratch:
        dest = Path(scratch)
        analyze(dest, records=records)
        if {f.name for f in folder.glob("*.csv")} != {f.name for f in dest.glob("*.csv")}:
            raise ValueError(f"Wrong table set in {folder}")
        for table in dest.glob("*.csv"):
            if table.read_bytes() != (folder / table.name).read_bytes():
                raise ValueError(f"{folder}/{table.name} does not match the raw data")
    return records


def key(record):
    return record["robot"], record["stats"]["task"], record["variant"]


def recheck(chunk):
    from rcl.sim import Humanoid

    from .agent import config
    from .replay import compare

    body, task, variant = key(chunk[0])
    with Humanoid(task, body, chunk[0]["stats"]["seed"], **config(task, variant)) as sim:
        for i, record in enumerate(chunk):
            seed = record["stats"]["seed"]
            if i:
                sim.reset(seed)
            try:
                compare(sim, record)
            except ValueError as exc:
                raise ValueError(f"{body}/{task}/{variant}/{seed}: {exc}") from exc
    return len(chunk)


def chunks(records, size=10):
    for _, group in itertools.groupby(records, key):
        while subset := list(itertools.islice(group, size)):
            yield subset


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("results"))
    parser.add_argument("--suites", nargs="+", choices=SUITES, default=SUITES)
    parser.add_argument("--physics", action="store_true", help="Requires scripts/setup-sim.sh")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("Use a positive worker count")
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[var] = "1"
    total = calls = ticks = 0
    for suite in args.suites:
        records = check_tables(args.root / suite)
        total += len(records)
        calls += sum(len(r["batches"]) for r in records)
        ticks += sum(r["stats"]["ticks"] for r in records)
        print(f"{suite}: records and CSVs match ({len(records)} episodes)", flush=True)
        if args.physics:
            done = 0
            with mp.get_context("spawn").Pool(args.workers) as pool:
                for count in pool.imap_unordered(recheck, chunks(records)):
                    done += count
                    if done % 100 == 0 or done == len(records):
                        print(f"{suite}: {done}/{len(records)} physics replays", flush=True)
            if done != len(records):
                raise ValueError(f"Incomplete replay in {suite}")
    print(f"Verified {total} episodes, {calls} batches, {ticks} control ticks.")


if __name__ == "__main__":
    main()
