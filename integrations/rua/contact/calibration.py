"""Bounded, offline device calibration. No language-model completions in this experiment."""

import argparse
import gc
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from rcl.compact import COMPACT

from ..report import require
from ..rsi import fingerprint, read_json, save
from .push import NOMINAL

DEVELOP = tuple(range(9020, 9044))
ROBOTS = ("h1hand", "h1")
SOURCE = "left.hand.sweep(box,goal)"


def strict(outcome):
    return bool(outcome["passed"] and not outcome["started_in_goal"] and
                outcome["hand_contact_ticks"] and not outcome["dropped"])


def evaluate(sim, seed):
    sim.reset(seed)
    trials = []
    for i in range(5):
        tree = sim.observe()
        if not tree["scene"]["remaining_ms"]:
            break
        receipt = sim.run(f"stroke-{i}", tree["snapshot"], SOURCE, syntax=COMPACT)
        ep = receipt["episode"]
        trials.append(dict(status=receipt["status"], code=receipt.get("error", {}).get("code"),
                           ms=receipt["elapsed_ms"], distance=ep["final_m"],
                           contacts=ep["hand_contact_ticks"], dropped=ep["dropped"]))
        if not receipt["elapsed_ms"]:
            break
    data = sim.episode.summary()
    return dict(seed=seed, strict=strict(data), start=data["initial_m"], best=data["best_m"],
                final=data["final_m"], dropped=data["dropped"], contact=bool(data["hand_contact_ticks"]),
                passed=data["passed"], ticks=data["ticks"], trials=trials)


def measure(chunk):
    from rcl.sim import Humanoid
    robot, spec, seeds = chunk
    with Humanoid("push", robot, seeds[0], sweep=spec) as sim:
        rows = [evaluate(sim, seed) for seed in seeds]
    # Upstream environment wrappers contain cycles that own native mesh buffers.
    del sim
    gc.collect()
    return rows


def score(rows):
    require([r["seed"] for r in rows] == list(DEVELOP), "Incomplete development trials")
    items = [r for r in rows if r["start"] >= 0.05]
    issues = Counter()
    for r in items:
        if r["strict"]:
            continue
        if r["dropped"]:
            issues["drop"] += 1
        elif not r["contact"]:
            issues["miss"] += 1
        elif any(t["code"] == "PATH_DEVIATION" for t in r["trials"]):
            issues["deviation"] += 1
        else:
            issues["residual"] += 1
    return dict(n=len(items), strict=sum(r["strict"] for r in items),
                dropped=sum(r["dropped"] for r in items), contact=sum(r["contact"] for r in items),
                mean_best_mm=round(sum(r["best"] for r in items)*1000/len(items), 3),
                ticks=sum(r["ticks"] for r in items), issues=dict(issues))


def trial(pool, robot, spec):
    chunks = [(robot, spec, DEVELOP[i:i+4]) for i in range(0, len(DEVELOP), 4)]
    rows = [row for chunk in pool.map(measure, chunks) for row in chunk]
    stats = score(rows)
    print(robot, spec["approach_m"], spec["stop_m"], spec["offset_m"], spec["segments_ms"], stats, flush=True)
    return dict(calibration=spec, rows=rows, stats=stats)


def proposals(current, phase):
    """Only calibration changes. Never alter contact scoring or workspace bounds."""
    s = current["calibration"]
    if not current["stats"]["issues"]:
        return
    if phase == "route":
        # Compare two approaches and sweep lengths when contact left a residual.
        for route, times in (("over", [300, 1000, 500, 1300]), ("flank", [760, 720, 360, 1260])):
            for stand in (0.23, 0.30):
                for stop in (0.0, 0.10, 0.16):
                    d = dict(s, approach_m=stand, stop_m=stop, segments_ms=times)
                    if route == "flank":
                        d["route"] = route
                    yield d
    if phase == "offset":
        for y in (-0.04, 0, 0.04, 0.08):
            for z in (0.0, 0.04, 0.08):
                yield dict(s, offset_m=[0, y, z], lift_m=round(0.18-z, 2))
    if phase == "speed":
        for ms in (820, 1040, 1400, 1740, 2120):
            yield dict(s, segments_ms=[*s["segments_ms"][:3], ms])
    if phase == "refine":
        x, y, z = s["offset_m"]
        for dx, dy in ((0.03, 0), (-0.03, 0), (0, 0.02), (0, -0.02)):
            yield dict(s, offset_m=[round(x+dx, 2), round(y+dy, 2), z])
        for da, ds in ((-0.03, 0), (0.03, 0), (0, -0.03), (0, 0.03)):
            a, b = round(s["approach_m"]+da, 2), round(s["stop_m"]+ds, 2)
            if a > b >= 0:
                yield dict(s, approach_m=a, stop_m=b)


def rank(test):
    x = test["stats"]
    return -x["strict"], x["dropped"], x["mean_best_mm"], x["ticks"]


def search(robot, evaluate_trial):
    tried, history = {}, []

    def add(spec):
        key = fingerprint(spec)
        if key not in tried:
            record = evaluate_trial(robot, spec)
            require(record["calibration"] == spec and score(record["rows"]) == record["stats"],
                    "Unexpected calibration record")
            tried[key] = record
        return key

    current = add(NOMINAL)
    original = tried[current]["stats"]
    for phase in ("route", "offset", "speed", "refine"):
        prev = tried[current]
        options = [current]
        for spec in proposals(prev, phase):
            key = add(spec)
            if key not in options:
                options.append(key)
        eligible = [o for o in options if tried[o]["stats"]["dropped"] <= original["dropped"]]
        selected = min(eligible, key=lambda o: rank(tried[o]))
        history.append(dict(phase=phase, parent=current, options=options, selected=selected))
        current = selected
        print(robot, phase, tried[current]["stats"], flush=True)
    return dict(robot=robot, trials=tried, history=history,
                selected=current, spec=tried[current]["calibration"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--folder", required=True, type=Path)
    args = p.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)

    def get(robot, spec):
        name = args.folder / (robot+"-"+fingerprint(spec)+".json")
        if not name.exists():
            save(name, trial(pool, robot, spec))
        return read_json(name)

    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for robot in ROBOTS:
            ledger = search(robot, get)
            path = args.folder/(robot+".json")
            if path.exists():
                require(read_json(path) == ledger, "Existing calibration ledger differs")
            else:
                save(path, ledger)
                save(args.folder/(robot+"-spec.json"), ledger["spec"])
