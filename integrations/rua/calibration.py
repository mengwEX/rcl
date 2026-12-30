"""Compare command and travel scales in isolation, well away from benchmark layouts."""

import argparse
import json
from pathlib import Path

import numpy as np

from ..robodojo.simulators import Isaac, MuJoCo, start_isaac
from ..robodojo.x5 import X5
from .workcell import CalibratedX5, home


def sweep(args):
    original = X5(args.raw, args.dojo)
    calibrated = CalibratedX5(args.raw, args.dojo)
    rig = Isaac(original, args.dojo) if args.backend == "isaac" else MuJoCo(original)
    rows = []
    for name, model in [("command", original), ("travel", calibrated)]:
        for percent in range(0, 101, 5):
            q = home()
            rig.initialize(q)
            for alpha in np.arange(1, 26)/25:
                opening = (1-alpha)*0.5 + alpha*(1-percent/100)
                control = model.initial(np.column_stack([q[:, :6], np.full(2, opening)]))
                rig.advance(control)
            joints = rig.joints()
            physical = (1-calibrated.openness(joints))*100
            indicated = (1-model.openness(joints))*100
            rows.append(dict(scale=name, target_percent=percent,
                             applied_mm=(control[:, 6:]*1000).tolist(),
                             measured_mm=(joints[:, 6:]*1000).tolist(),
                             travel_percent=physical.tolist(), indicated_percent=indicated.tolist()))
    result = dict(backend=args.backend, duration_ms=1000, initial_mm=22, rows=rows, error_pp={})
    for name in ("command", "travel"):
        report = result["error_pp"][name] = {}
        for key in ("travel_percent", "indicated_percent"):
            values = np.asarray([np.abs(np.array(r[key])-r["target_percent"])
                                 for r in rows if r["scale"] == name])
            report[key] = dict(mean=float(values.mean()), maximum=float(values.max()),
                               windows_both_within_8=int((values <= 8).all(axis=1).sum()))
    with args.out.open("x") as stream:
        print(json.dumps(result, indent=2, allow_nan=False), file=stream)
    print("RCL_SWEEP_COMPLETE", args.backend, result["error_pp"], flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("raw", "dojo", "out"):
        p.add_argument("--"+key, required=True, type=Path)
    p.add_argument("--backend", choices=("isaac", "mujoco"), required=True)
    args = p.parse_args()
    app = start_isaac(args.dojo) if args.backend == "isaac" else None
    try:
        sweep(args)
    finally:
        if app:
            app.close(wait_for_replicator=False, skip_cleanup=True)
