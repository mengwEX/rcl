"""Recompile model output and rerun MuJoCo without loading a language model."""

import argparse
import hashlib
import os
from pathlib import Path

import numpy as np

from rcl.adapter import Adapter
from rcl.compact import COMPACT

from .assets import DEFAULT
from .operator import CARDS, snapshot
from .report import HERE, REVISIONS, read, require, verify
from .scenes import Trial
from .workcell import Bench


def comparable(receipt):
    return {k: v for k, v in receipt.items() if k not in ("before", "after")}


def replay(bench, row, pixels=False):
    verify(row)
    case = Trial(row["seed"])
    require((case.instruction(), case.points, case.colors, case.targets) ==
            (row["instruction"], row["points"], row["colors"], row["goals"]), "Task changed")
    driver = bench.reset(case.points, case.colors)
    host = Adapter(driver)
    before = driver.state()
    variant = row["variant"]
    syntax = COMPACT if variant in ("short", "offset") else "rcl"
    for i, step in enumerate(row["steps"]):
        tree = host.observe()
        require(snapshot(tree, CARDS[variant]) == step["observation"], "Different operator observation")
        if pixels:
            raw = bench.rgb().tobytes()
            require(hashlib.sha256(raw).hexdigest() == step["rgb_sha256"], "RGB or local renderer changed")
        source = step["generation"]["raw"]
        check = host.check(tree["snapshot"], source, syntax=syntax)
        if "check" in step:
            require(check == step["check"], f"Preflight changed on turn {i}")
        reply = host.run(f"turn-{i}", tree["snapshot"], source, syntax=syntax)
        require(comparable(reply) == comparable(step["receipt"]), f"Receipt changed on turn {i}")
        case.after(bench, reply["elapsed_ms"] > 0)
        require(case.measure(before, driver.state()) == step["evaluation"], f"Score changed on turn {i}")
    np.testing.assert_allclose(driver.trace, row["trace"], rtol=0, atol=1e-9)
    return len(driver.trace)-1


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--assets", type=Path, default=DEFAULT)
    p.add_argument("--root", type=Path, default=HERE)
    p.add_argument("--stage", choices=("initial", "examples", "lines", "holdout"), default="holdout")
    p.add_argument("--seed", type=int)
    p.add_argument("--variant")
    p.add_argument("--pixels", action="store_true", help="Also require byte-identical renderings")
    args = p.parse_args()
    if args.variant and args.variant not in REVISIONS[args.stage]:
        p.error("Unknown variant for this stage")
    os.environ.setdefault("MUJOCO_GL", "egl")
    bench = Bench(args.assets, args.assets)
    episodes, ticks, passed = 0, 0, 0
    try:
        for row in read(args.root / (args.stage+".jsonl.gz")):
            if args.variant and row["variant"] != args.variant:
                continue
            if args.seed is not None and row["seed"] != args.seed:
                continue
            try:
                ticks += replay(bench, row, args.pixels)
            except Exception as exc:
                raise RuntimeError(f"Mismatch in {row['variant']} seed {row['seed']}") from exc
            passed += row["passed"]
            episodes += 1
            if episodes % 50 == 0:
                print(episodes, "checked", flush=True)
    finally:
        bench.close()
    require(episodes > 0, "No matching rows")
    print(f"{episodes} episodes, {passed} successes and {ticks} control ticks reproduced")


if __name__ == "__main__":
    main()
