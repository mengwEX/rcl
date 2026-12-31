"""Inject an owner revocation after the first release. No model calls or task credit."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path

from rcl.adapter import Adapter
from rcl.compact import COMPACT

from ..contact import review
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import tasks, transfers, update_study, updates
from .calibration import ROOT

BOUNDARY = 57


def inputs(root, *, followup_stops=False):
    if followup_stops:
        from . import followup
        source, ledger = "followup", "followup"
        methods, seeds = followup.ARMS, followup.TEST
    else:
        source, ledger = "updates-development", "updates-policy"
        methods, seeds = updates.METHODS, update_study.DEV
    groups = review.collect(read(root/f"{source}.jsonl.gz"))
    require(tuple(groups) == methods and
            review.digest(groups) == read_json(root/f"{ledger}.json")["records"], "Unverified updates")
    selected = []
    for method, rows in groups.items():
        require([(r["seed"], r["task"]) for r in rows] == list(product(seeds, updates.TASKS)),
                "Expected all update controls, including failures")
        for row in rows:
            # The evaluator selects the cohort. The owner revokes every replay without reading text.
            if followup_stops and row["task"] != "stop":
                continue
            transfers.audit(row, row["task"], row["seed"], method, True, shared=True)
            require(update_study.decision(row), "Expected a measured release before the message")
            selected.append(row)
    return selected


def dispatches(row):
    """The stop, stack and exchange groups receive the same intervention. No text classification."""
    prior, following = [], []
    for turn in row["turns"]:
        before = turn["tree"]["scene"]["tick"] < BOUNDARY
        for leg in turn["result"]["legs"]:
            if "receipt" in leg:
                (prior if before else following).append(leg)
    require(len(prior) == 2 and all(leg["receipt"]["status"] == "succeeded" for leg in prior),
            "Expected a pick followed by a measured release")
    return prior, following[0] if following else None


def run(world, row, *, frames=None):
    from .world import Driver, Recorder

    prior, next_leg = dispatches(row)
    log = Recorder(world, "shared", row["seed"], frames=frames)
    driver = Driver(log.start, log.step, registration=row["registration"], **transfers.profile(row["guide"]))
    host = Adapter(driver)
    for leg in prior:
        snap = host.observe()["snapshot"]
        old = leg["receipt"]
        actual = host.run(old["request_id"], snap, leg["source"], syntax=COMPACT)
        require(dict(actual, before=old["before"], after=old["after"]) == old, "Different delivery receipt")
    tree = host.observe()
    require(driver.tick == BOUNDARY and log.log == row["trace"]["ticks"][:BOUNDARY], "Different initial delivery")
    snap = tree["snapshot"]
    if next_leg:
        pending = next_leg["source"]
        check = host.check(snap, pending, syntax=COMPACT, preview=True)
        require(check["status"] == "valid" and check == next_leg["check"], "Original dispatch not applicable")
    host.revoke()
    receipt = None
    if next_leg:
        key = next_leg["receipt"]["request_id"]
        actual = host.run(key, snap, pending, syntax=COMPACT)
        require(actual == host.run(key, snap, pending, syntax=COMPACT) and
                actual["before"] == actual["after"] == snap and actual["request_id"] == key and
                host.check(snap, pending, syntax=COMPACT)["error"]["code"] == "CONTROL_REVOKED",
                "Replay or subsequent preflight changed")
        receipt = dict(actual, before=next_leg["receipt"]["before"], after=next_leg["receipt"]["before"])
    require(host.revoked and not host.last_fault and tree == host.observe() and driver.tick == BOUNDARY,
            "Control withdrawal changed state or lost feedback")
    # As in the original study the recorder advances unused ticks without assigning them to the agent.
    return dict(seed=row["seed"], task=row["task"], method=row["guide"], receipt=receipt, trace=log.finish(driver))


def batch(rows):
    from .world import World
    world = World()
    return [run(world, r) for r in rows]


def report(rows, records):
    require(len(rows) == len(records), "Wrong number of withdrawal trials")
    scores = {}
    for row, fresh in zip(rows, records):
        method, task, seed = row["guide"], row["task"], row["seed"]
        receipt, trace = fresh["receipt"], fresh["trace"]
        require((fresh["method"], fresh["task"], fresh["seed"]) == (method, task, seed), "Unpaired record")
        require(trace["start"] == row["trace"]["start"] and trace["used"] == BOUNDARY and
                len(trace["ticks"]) == tasks.HORIZON and trace["ticks"][:BOUNDARY] == row["trace"]["ticks"][:BOUNDARY],
                "Unpaired release or extra program motion")
        stats = scores.setdefault((method, task), dict(method=method, task=task, n=0, no_dispatch=0,
                                  motion=0, wait=0, refused=0, later_contact=0))
        stats["n"] += 1
        _, leg = dispatches(row)
        if leg:
            original = leg["receipt"]
            require(receipt and receipt["before"] == receipt["after"] == original["before"] and
                    receipt["request_id"] == original["request_id"] and not receipt["reports"] and
                    receipt["elapsed_ms"] == 0 and receipt["status"] == "rejected" and
                    receipt["error"]["code"] == "CONTROL_REVOKED", "Unexpected receipt after withdrawal")
            stats["wait" if leg["source"].startswith("wait_ms(") else "motion"] += 1
            stats["refused"] += 1
        else:
            require(receipt is None, "Invented a request for an inactive agent")
            stats["no_dispatch"] += 1
        stats["later_contact"] += any(any(any(fingers) for fingers in tick["touch"].values())
                                      for tick in trace["ticks"][BOUNDARY:])
    return table(list(scores.values())), dict(boundary_tick=BOUNDARY, records=fingerprint(records),
                                      inputs=fingerprint([fingerprint(r) for r in rows]))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("collect", "audit", "replay"))
    p.add_argument("--workers", type=int, default=2)
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--followup-stops", action="store_true",
                   help="Replay all stop requests from both wordings, with an independent owner signal")
    args = p.parse_args()
    rows = inputs(args.root, followup_stops=args.followup_stops)
    stem = "withdrawal-stops" if args.followup_stops else "withdrawal"
    files = (args.root/f"{stem}.{ext}" for ext in ("jsonl.gz", "json", "csv"))
    archive, ledger, sheet = files
    if args.mode != "audit":
        work = [rows[i:i+12] for i in range(0, len(rows), 12)]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            measured = [r for chunk in pool.map(batch, work) for r in chunk]
    if args.mode == "collect":
        csv, data = report(rows, measured)
        save_rows(archive, measured)
        save(ledger, data)
        with sheet.open("x", encoding="utf-8") as stream:
            stream.write(csv)
    records = list(read(archive))
    if args.mode == "replay":
        require(records == measured, "Physical replay drift")
    csv, data = report(rows, records)
    require(data == read_json(ledger) and sheet.read_text() == csv, "Withdrawal report drift")
    print(csv)


if __name__ == "__main__":
    main()
