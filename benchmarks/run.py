"""Reproducible paired episodes. Run with python -m benchmarks.run --help."""

import argparse
import gzip
import hashlib
import importlib.metadata
import itertools
import json
import multiprocessing as mp
import os
import platform
import time
from pathlib import Path

from rcl.language import PROFILE
from rcl.sim import Humanoid
from rcl.sim.backend import REVISION, ROBOTS, TASKS

from .agent import CASES, PATH_CASES, config, header, programs


def evaluate(robot, variant):
    """Give the planner scene measurements and capabilities only."""
    tree = robot.observe()
    scene = robot.scene()
    initial = scene
    planner = programs(robot.task, variant, tree, scene)
    cmd = next(planner)
    transcript = []
    while True:
        source = header(tree["profile"]) + cmd
        snapshot = tree["snapshot"]
        response = robot.run(f"batch-{len(transcript)}", snapshot, source)
        if response["status"] == "rejected":
            raise RuntimeError(f"{source} was rejected: {response['error']}")
        if response["elapsed_ms"] <= 0:
            raise RuntimeError("Episode made no progress")
        # Keep the RCL result and task status separate, including terminal interrupts.
        transcript.append(dict(source=source, result=response))
        tree = robot.observe()
        scene = robot.scene() if tree["profile"] == PROFILE else tree["scene"]
        if not scene["remaining_ms"]:
            break
        try:
            cmd = planner.send(scene)
        except StopIteration:
            cmd = f'.wait({min(10000, scene["remaining_ms"])}ms)'
    stats = robot.episode.summary()
    if stats["passed"] is None or sum(t["result"]["elapsed_ms"] for t in transcript) != stats["elapsed_ms"]:
        raise RuntimeError("Incomplete benchmark episode")
    return dict(robot=robot.robot, variant=variant, profile=robot.profile,
                initial=initial, batches=transcript, stats=stats)


def run_chunk(args):
    task, robot, variant, seeds = args
    results = []
    with Humanoid(task, robot, seeds[0], **config(task, variant)) as sim:
        for i, seed in enumerate(seeds):
            if i:
                sim.reset(seed)
            results.append(evaluate(sim, variant))
    return results


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=["initial", "paths"], default="initial")
    parser.add_argument("--tasks", nargs="+", choices=TASKS)
    parser.add_argument("--robots", nargs="+", choices=ROBOTS, default=list(ROBOTS))
    parser.add_argument("--start", type=int, default=100)
    parser.add_argument("--count", type=int, default=50)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", type=Path, default=Path("runs/benchmark"))
    parser.add_argument("--resume", action="store_true", help="Reuse matching completed chunks")
    args = parser.parse_args()
    args.cases = PATH_CASES if args.suite == "paths" else CASES
    args.tasks = args.tasks or list(args.cases)
    if any(t not in args.cases for t in args.tasks):
        parser.error("Unsupported task in this suite")
    if args.start < 0 or args.count <= 0 or args.workers <= 0 or args.start + args.count > 2**32:
        parser.error("Invalid worker count or seed range")
    return args


def main():
    args = parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[key] = "1"
    start = time.monotonic()
    seeds = list(range(args.start, args.start + args.count))
    # Group resets to amortize MuJoCo model and policy loading.
    jobs = [(task, robot, variant, seeds[i:i + 10])
            for task, robot in itertools.product(args.tasks, args.robots)
            for variant in args.cases[task] for i in range(0, len(seeds), 10)]
    total = sum(len(job[-1]) for job in jobs)
    # Atomic chunks survive interrupted workers. A change in agent/adapter code
    # invalidates the local cache. Resume never chooses between duplicate scores.
    root = Path(__file__).resolve().parents[1]
    sources = sorted((root / "rcl").rglob("*.py")) + [root / f"benchmarks/{name}.py" for name in ("agent", "paths")]
    fingerprint = hashlib.sha256(b"".join(path.read_bytes() for path in sources)).hexdigest()[:16]
    cache = args.out / ".chunks" / fingerprint
    cache.mkdir(parents=True, exist_ok=True)
    def part(job):
        task, robot, variant, subset = job
        return cache / f"{task}-{robot}-{variant}-{subset[0]}-{subset[-1]}.jsonl.gz"

    pending = [job for job in jobs if not (args.resume and part(job).is_file())]
    done = total - sum(len(job[-1]) for job in pending)
    with mp.get_context("spawn").Pool(args.workers) as pool:
        for job, rows in zip(pending, pool.imap(run_chunk, pending)):
            path = part(job)
            temp = path.with_suffix(".tmp")
            with gzip.open(temp, "wt", encoding="utf-8") as dst:
                for record in rows:
                    dst.write(json.dumps(record, allow_nan=False, separators=(",", ":")) + "\n")
            temp.replace(path)
            done += len(rows)
            print(f'{done}/{total} {rows[0]["robot"]} {rows[0]["stats"]["task"]} '
                  f'{rows[0]["variant"]} {sum(r["stats"]["passed"] for r in rows)}/{len(rows)}',
                  flush=True)
    with gzip.open(args.out / "episodes.jsonl.gz.tmp", "wb") as dst:
        for job in jobs:
            with gzip.open(part(job), "rb") as chunk:
                dst.write(chunk.read())
    (args.out / "episodes.jsonl.gz.tmp").replace(args.out / "episodes.jsonl.gz")
    packages = ("mujoco", "gymnasium", "numpy", "torch", "dm-control", "jax", "scipy")
    meta = dict(
        humanoidbench=REVISION, workers=args.workers, start=args.start, count=args.count,
        tasks=args.tasks, robots=args.robots, suite=args.suite, cases={t: args.cases[t] for t in args.tasks},
        episodes=total, resumed_chunks=len(jobs)-len(pending), wall_seconds=round(time.monotonic() - start, 3),
        platform=platform.system(), python=platform.python_version(),
        packages={p: importlib.metadata.version(p) for p in packages},
    )
    (args.out / "manifest.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
