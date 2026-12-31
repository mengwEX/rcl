"""Two paired H1Hand studies of index displacement with and without palm feedback."""

import argparse
import hashlib
import json
import math
import statistics
from pathlib import Path

from rcl.compact import COMPACT
from rcl.receipt import verify_success

OUT = Path(__file__).resolve().parents[1] / "results/fingers/index.json"
DEVELOPMENT = range(4)
TEST = range(62800, 62824)
DRIVERS = ("free", "anchored")
GUIDED = ("anchored", "guided")
ROTATION_TEST = range(62824, 62848)
TRIALS = (
    (("up", "down", 12, 800), ("down", "up", 12, 600), ("right", "left", 4, 800)),
    (("down", "up", 4, 600), ("up", "down", 4, 1600), ("right", "left", 12, 800)),
)


def command(left, right, mm, ms):
    return (f"parallel(left.hand.index.move_mm({left},{mm},{ms}ms),"
            f"right.hand.index.move_mm({right},{mm},{ms}ms))")


def encode(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":"))


def digest(observation):
    data = {k: v for k, v in observation.items() if k != "snapshot"}
    return hashlib.sha256(encode(data).encode()).hexdigest()


def sample(robot, code, key):
    import numpy as np

    before = robot.observe()
    support = []
    robot.on_tick = lambda h, _: support.append(h.episode.support(h.u))
    result = robot.run(key, before["snapshot"], code, syntax=COMPACT)
    robot.on_tick = None
    after = robot.observe()
    if result["status"] == "succeeded":
        verify_success(before, code, result, after, request_id=key, syntax=COMPACT)
    item = dict(code=code, before=digest(before), after=digest(after), status=result["status"],
                ms=result["elapsed_ms"], double_ticks=support.count("both"), pads=[])
    if "error" in result:
        item["error"] = result["error"]["code"]
    for report in result["reports"]:
        path = report["action"]["target"]
        palm = path.rsplit(".", 1)[0]

        def positions(tree):
            state = next(n["state"] for n in tree["nodes"] if n["path"] == path)
            return np.array([tree["scene"]["sites"][palm]["position_m"], state["position_m"]])

        drift, local = 1000 * (positions(after) - positions(before))
        actual = np.array(report["actual"]) * 1000
        goal = np.array(report["goal"]) * 1000
        # All displacement errors are Euclidean, including off-axis motion.
        item["pads"].append(dict(path=path, goal_mm=goal.tolist(), actual_mm=actual.tolist(),
                                 drift_mm=float(np.linalg.norm(drift)), relative_mm=local.tolist(),
                                 relative_error_mm=float(np.linalg.norm(local - goal)),
                                 error_mm=1000 * report["error"], status=report["status"]))
    return item


def episode(robot, seed, trial, driver):
    robot.reset(seed)
    stand = robot.run("stand", robot.observe()["snapshot"], "body.stand(2000ms)", syntax=COMPACT)
    if stand["status"] != "succeeded":
        raise ValueError(f"Could not prepare opening stance on {seed}")
    if driver in DRIVERS:
        for pad in robot.pads.values():
            pad.guide = lambda controller, plan, target: target
    if driver == "free":
        # Experimental control. Preserve the same finger servo and balance controller.
        # Only this reset's StandController loses its arm feedback for the three moves.
        robot.controller._servo = lambda side, target: None
    return dict(seed=seed, trial=trial, driver=driver,
                groups=[sample(robot, command(*args), f"pair-{i}") for i, args in enumerate(TRIALS[trial])])


def summarize(rows, drivers=DRIVERS):
    summary = {}
    for driver in drivers:
        episodes = [r for r in rows if r["driver"] == driver]
        groups = [g for e in episodes for g in e["groups"]]
        pads = [p for g in groups for p in g["pads"]]
        record = dict(episodes=len(episodes), groups=len(groups), planned_pads=2 * len(groups), measured=len(pads),
                      complete=sum(all(g["status"] == "succeeded" for g in e["groups"]) for e in episodes),
                      both=sum(g["status"] == "succeeded" for g in groups),
                      passed=sum(p["status"] == "succeeded" for p in pads),
                      double_ticks=sum(g["double_ticks"] for g in groups), ticks=sum(g["ms"] // 20 for g in groups))
        for field in ("error_mm", "drift_mm", "relative_error_mm"):
            values = sorted(p[field] for p in pads)
            if values:
                record[field] = dict(median=statistics.median(values), p95=values[math.ceil(.95 * len(values))-1],
                                     maximum=max(values))
        if drivers == GUIDED:
            record["relative_passed"] = sum(p["relative_error_mm"] <= 1.5 for p in pads)
            record["both_frames"] = sum(p["relative_error_mm"] <= 1.5 and
                                        p["status"] == "succeeded" for p in pads)
        summary[driver] = record
    pairs = {}
    for a, b in zip(rows[::2], rows[1::2]):
        if (a["seed"], a["trial"], a["groups"][0]["before"]) != (b["seed"], b["trial"], b["groups"][0]["before"]):
            raise ValueError("Unmatched opening stance")
        for free, held in zip(a["groups"], b["groups"]):
            count = (free["status"] == "succeeded", held["status"] == "succeeded")
            key = {(True, True): "both", (False, True): "gained",
                   (True, False): "lost", (False, False): "neither"}[count]
            pairs[key] = pairs.get(key, 0) + 1
    return dict(**summary, paired_groups=pairs)


def run(seeds, drivers):
    from rcl.sim import Humanoid

    with Humanoid("stand", "h1hand", seeds[0], fingertips=True) as robot:
        rows = [episode(robot, seed, trial, driver) for seed in seeds
                for trial in range(len(TRIALS)) for driver in drivers]
    return dict(summary=summarize(rows, drivers), episodes=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("measure", "replay"))
    parser.add_argument("--development", action="store_true")
    parser.add_argument("--rotation", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    alternate = OUT.with_name("rotation.json")
    args.out = args.out or (alternate if args.rotation else OUT)
    if args.development and args.out.resolve() in (OUT.resolve(), alternate.resolve()):
        parser.error("Give development runs a separate --out")
    seeds = ROTATION_TEST if args.rotation else TEST
    result = run(DEVELOPMENT if args.development else seeds, GUIDED if args.rotation else DRIVERS)
    print(json.dumps(result["summary"], indent=2))
    payload = encode(result) + "\n"
    if args.action == "measure":
        with args.out.open("x", encoding="utf-8") as dst:
            dst.write(payload)
    elif args.out.read_text(encoding="utf-8") != payload:
        raise ValueError("Index pad replay differs from the recorded measurements")


if __name__ == "__main__":
    main()
