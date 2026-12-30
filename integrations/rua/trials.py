"""Paired language evaluation on the independent bench, with no evaluator input to RUA."""

import argparse
import gzip
import hashlib
import json
import os
from dataclasses import asdict
from pathlib import Path

from rcl.adapter import Adapter
from rcl.compact import COMPACT

from .operator import CARDS, MODEL, REVISION, Operator, messages, receipt, snapshot
from .scenes import Trial
from .workcell import Bench

SPLITS = dict(development=range(24), holdout=range(100, 180))
ROUNDS = 3


def attempt(operator, bench, agent, instruction, memory, variant, images=None):
    tree = agent.observe()
    image = bench.rgb()
    if images:
        image.save(images / f"{len(memory)}.png")
    response = operator.generate(messages(instruction, image, tree, memory, CARDS[variant]))
    source = response.raw
    syntax = COMPACT if variant in ("short", "offset") else "rcl"
    check = agent.check(tree["snapshot"], source, syntax=syntax)
    result = agent.run(f"turn-{len(memory)}", tree["snapshot"], source, syntax=syntax)
    if (check["status"] == "rejected") != (result["status"] == "rejected"):
        raise RuntimeError("Inconsistent preflight")

    memory.append(dict(source=response.raw, result=receipt(result)))
    return dict(observation=snapshot(tree, CARDS[variant]), rgb_sha256=hashlib.sha256(image.tobytes()).hexdigest(),
                generation=asdict(response), source=source, check=check, receipt=result)


def episode(operator, bench, seed, variant, images=None):
    case = Trial(seed)
    driver = bench.reset(case.points, case.colors)
    before = driver.state()
    agent = Adapter(driver)
    memory, steps = [], []
    if images:
        images.mkdir(parents=True, exist_ok=True)
    for _ in range(ROUNDS):
        record = attempt(operator, bench, agent, case.instruction(), memory, variant, images)
        # Only the independent benchmark, outside the model call, can access this evaluation.
        case.after(bench, record["receipt"]["elapsed_ms"] > 0)
        record["after"] = driver.state()
        record["evaluation"] = case.measure(before, record["after"])
        steps.append(record)
        if record["evaluation"]["passed"]:
            break
    return dict(seed=seed, family=case.family, variant=variant, instruction=case.instruction(),
                initial=before, goals=case.targets, colors=case.colors, points=case.first,
                final_points=case.points, steps=steps, trace=driver.trace,
                passed=steps[-1]["evaluation"]["passed"])


def run(args):
    os.environ.setdefault("MUJOCO_GL", "egl")
    operator = Operator(args.model, args.device)
    bench = Bench(args.raw, args.dojo)
    seeds = SPLITS[args.split]
    args.out.mkdir(exist_ok=True, parents=True)
    try:
        for index, seed in enumerate(seeds):
            # Rotate which condition starts within each seed to distribute warm-up.
            position = index % len(args.variant)
            variants = args.variant[position:] + args.variant[:position]
            for variant in variants:
                name = f"{variant}-{seed:04d}"
                path = args.out / (name+".json.gz")
                if path.exists():
                    if not args.resume:
                        raise FileExistsError(path)
                    with gzip.open(path) as file:
                        old = json.load(file)
                    if old["seed"] != seed or old["variant"] != variant or old["revision"] != REVISION:
                        raise RuntimeError(f"Unexpected previous record {path}")
                    continue
                row = episode(operator, bench, seed, variant, args.out / name if args.images else None)
                row.update(model=MODEL, revision=REVISION)
                payload = json.dumps(row, separators=(",", ":"), allow_nan=False).encode()
                tmp = path.with_suffix(".tmp")
                tmp.write_bytes(gzip.compress(payload, mtime=0))
                tmp.replace(path)
                print(name, row["family"], "pass" if row["passed"] else "miss",
                      [(s["generation"]["output_tokens"], s["receipt"]["status"],
                        s["receipt"].get("error", {}).get("code")) for s in row["steps"]], flush=True)
    finally:
        bench.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("raw", "dojo", "out"):
        p.add_argument("--"+key, required=True, type=Path)
    p.add_argument("--model", type=Path, help="Verified local copy of "+REVISION)
    p.add_argument("--device", default="cuda")
    p.add_argument("--split", choices=SPLITS, default="development")
    p.add_argument("--variant", nargs="+", choices=CARDS, default=["explicit"])
    p.add_argument("--images", action="store_true", help="Keep every model input PNG locally")
    p.add_argument("--resume", action="store_true", help="Skip completed episodes after interruption")
    run(p.parse_args())
