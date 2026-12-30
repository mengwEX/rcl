"""Fixed RCL controls on separate device seeds. Query no model and report no agent scores."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from rcl.adapter import Adapter
from rcl.compact import COMPACT

from ..report import HERE, read, require
from ..rsi import fingerprint, save_rows
from .tasks import TASKS, layout, route, score

ROOT = HERE/"tabletop"
SEEDS = range(12000, 12032)
VARIANTS = ("direct", "short", "clear")
DEVICE = {}


def sources(task, spec, variant):
    approach = "reach" if variant == "direct" else "approach"
    height = 50 if variant == "short" else 100
    for k, destination in route(task, spec):
        yield (f"tool.gripper.curl_pct(0)\ntool.{approach}({k})\ntool.gripper.clamp()\n"
               f"tool.move_mm(up,{height})")
        yield (f"tool.{approach}({destination})\ntool.gripper.curl_pct(0)\ntool.move_mm(up,{height})")


def evaluate(args):
    from .world import PROFILE, Driver, Recorder, World
    task, seed, variant = args
    if not DEVICE:
        DEVICE[0] = World()
    world = DEVICE[0]
    record = Recorder(world, task, seed)
    driver = Driver(record.start, record.step, **PROFILE)
    host, calls = Adapter(driver), []
    for i, src in enumerate(sources(task, world.spec, variant)):
        reply = host.run(f"cal-{i}", host.observe()["snapshot"], src, syntax=COMPACT)
        require(host.last_fault is None, "Device fault")
        calls.append(dict(source=src, status=reply["status"], error=reply.get("error")))
    trace = record.finish(driver)
    return dict(task=task, seed=seed, variant=variant, calls=calls, trace=fingerprint(trace),
                outcome=score(task, world.spec, trace))


def grid():
    return [(task, seed, variant) for task in TASKS for seed in SEEDS for variant in VARIANTS]


def compute(workers):
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(evaluate, grid(), chunksize=4))


def report(rows):
    require([(r["task"], r["seed"], r["variant"]) for r in rows] == grid(), "Probe grid drift")
    for r in rows:
        task, variant = r["task"], r["variant"]
        calls = sources(task, layout(task, r["seed"]), variant)
        require([t["source"] for t in r["calls"]] == list(calls), "Changed fixed probes")
    result = {}
    for task in TASKS:
        result[task] = {}
        for v in VARIANTS:
            data = [r for r in rows if r["task"] == task and r["variant"] == v]
            result[task][v] = dict(n=len(data), strict=sum(r["outcome"]["strict"] for r in data),
                                   stable_pair=sum(r["outcome"]["stable"] == 2 for r in data),
                                   clear=sum(r["outcome"]["clear"] for r in data),
                                   dropped=sum(r["outcome"]["dropped"] for r in data),
                                   reached=sum(all(c["status"] == "succeeded" for c in r["calls"]) for r in data))
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("fit", "audit", "replay"))
    p.add_argument("--archive", type=Path, default=ROOT/"probes.jsonl.gz")
    p.add_argument("--workers", type=int, default=3)
    args = p.parse_args()
    if args.command == "fit":
        args.archive.parent.mkdir(parents=True, exist_ok=True)
        data = compute(args.workers)
        report(data)
        save_rows(args.archive, data)
    data = list(read(args.archive))
    if args.command == "replay":
        require(data == compute(args.workers), "Mechanical probes drifted")
    print(report(data))


if __name__ == "__main__":
    main()
