"""Verify all three requested sequences on every shared layout. No agent is queried."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path

from rcl.adapter import Adapter
from rcl.macro import bind, dispatch

from ..plan import execute
from ..report import read, require
from ..rsi import fingerprint, read_json, save, save_rows
from . import lessons, tasks, transfers
from .calibration import ROOT
from .completion import loads
from .trials import LIMIT

SEEDS = tuple(range(41472, 41504))


def probe(seeds, use_patterns=False):
    from .world import Driver, Recorder, World
    world = World()
    rows = []
    for seed, task in product(seeds, tasks.TASKS):
        log = Recorder(world, "shared", seed)
        driver = Driver(log.start, log.step, registration={"samples": {}}, **transfers.profile("checked"))
        host = Adapter(driver)
        tree = host.observe()
        require(lessons.support(tree) == (2, 3, 2, 2), "Shared table changed")
        route = tasks.route(task, world.spec)
        source = "\n".join([f"tool.transfer({a},{dest})" for a, dest in route]+["wait_remaining()"])

        if use_patterns:
            # This is a mechanical equivalence test. Never offer the grading route to the operator.
            library = dict(zip(("a", "b", "c"), read_json(lessons.LIBRARY)))
            order = {"match": "b", "stack": "a", "swap": "c"}[task]
            args = [order, route[0][0], route[1][0], route[0][1]]
            if task == "match":
                args.append(route[1][1])
            control = "tool.apply("+",".join(args)+")\nwait_remaining()"
            require(bind(control, tree, library=library) == source, "Pattern changes canonical transfers")
            flow = dispatch(control, tree, LIMIT, "probe", library=library)
        else:
            flow = transfers.flow(source, tree, LIMIT, "checked", 0)
        result = execute(flow, lambda name, args: getattr(host, name)(**args))
        trace = log.finish(driver)
        outcome = tasks.score(task, world.spec, trace)
        rows.append(dict(seed=seed, task=task, source=source, scene=fingerprint(tree["scene"]), trace=fingerprint(trace),
                         status=result["status"], outcome=outcome, multiple=loads(trace)[1]))
    return rows


def compute(workers, use_patterns=False):
    with ProcessPoolExecutor(max_workers=workers) as pool:
        groups = [SEEDS[i:i+4] for i in range(0, len(SEEDS), 4)]
        return [v for block in pool.map(probe, groups, [use_patterns]*len(groups)) for v in block]


def evaluate(rows):
    require([(r["seed"], r["task"]) for r in rows] == list(product(SEEDS, tasks.TASKS)),
            "Wrong shared mechanical grid")
    for seed in SEEDS:
        group = [r for r in rows if r["seed"] == seed]
        require(len({r["scene"] for r in group}) == 1 and len({r["source"] for r in group}) == 3,
                "Goals or initial geometry collapsed")
    return dict(n=len(rows), records=fingerprint(rows),
                strict=sum(r["outcome"]["strict"] for r in rows),
                complete=sum(r["status"] == "succeeded" and r["outcome"]["used"] == tasks.HORIZON for r in rows),
                multiple=sum(bool(r["multiple"]) for r in rows))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("compare", "audit", "replay", "patterns"))
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--root", type=Path, default=ROOT)
    args = p.parse_args()
    source, ledger = (args.root/("shared-calibration."+ext) for ext in ("jsonl.gz", "json"))
    if args.mode == "compare":
        save_rows(source, compute(args.workers))
    rows = list(read(source))
    result = evaluate(rows)
    if args.mode == "compare":
        save(ledger, result)
    require(result == read_json(ledger), "Changed shared fixture")
    if args.mode in ("replay", "patterns"):
        require(rows == compute(args.workers, args.mode == "patterns"), "Shared mechanical replay drift")
    print(result)


if __name__ == "__main__":
    main()
