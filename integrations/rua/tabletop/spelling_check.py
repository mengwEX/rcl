"""Mechanical equivalence only. Keep the scoring route out of every operator prompt."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from rcl import macro, script
from rcl.adapter import Adapter

from ..plan import execute
from ..report import read, require
from ..rsi import fingerprint
from . import patterns, registration, shared_calibration, spelling, transfers
from .calibration import ROOT
from .trials import LIMIT


def probe(group):
    from .camera import camera
    from .world import Driver, Recorder, World
    library = patterns.library("named")
    world = World()
    with camera(world) as render:
        for r in group:
            log = Recorder(world, "shared", r["seed"])
            observed = registration.observe(render, True)
            driver = Driver(log.start, log.step, registration=observed, **transfers.profile("semantic"))
            host = Adapter(driver)
            tree = host.observe()
            candidates = spelling.offers(tree, LIMIT, "semantic")
            require(len(candidates) == 7, "Expected both orders of all three programs and a wait")
            selected, = [code for code in candidates if code != script.REST and
                         macro.bind(code, tree, library=library, tags=True)+"\n"+script.REST == r["source"]]
            slots = LIMIT
            for i, code in enumerate((selected, script.REST)):
                data = execute(spelling.flow(code, host.observe(), slots, "semantic", i),
                               lambda name, args: getattr(host, name)(**args))
                require(data["status"] == "succeeded", "Offered mechanical choice failed")
                slots -= len(data["legs"])
            require(fingerprint(log.finish(driver)) == r["trace"], "Transfer physics changed")
    return len(group)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    records = list(read(args.root/"shared-calibration.jsonl.gz"))
    shared_calibration.evaluate(records)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        groups = [records[i:i+12] for i in range(0, len(records), 12)]
        print(sum(pool.map(probe, groups)), "measured program spellings reproduced their motion traces")


if __name__ == "__main__":
    main()
