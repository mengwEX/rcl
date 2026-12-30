"""Probe actual counterfactual hand outcomes separately from live RUA inference."""

import argparse
import gc
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from rcl.compact import COMPACT, expand
from rcl.language import RCLError, compile_rcl

from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from .calibration import ROBOTS, strict
from .evidence import ROOT
from .hands_calibration import SIDES
from .hands_study import DEVELOP, options

SPLITS = dict(fit=tuple(range(29200, 29296)), check=tuple(range(29400, 29448)), diagnosis=DEVELOP)
SEEDS = sum(SPLITS.values(), ())
GEOMETRY = ("approach", "box", "rear", "side")
PROBES = ("one", "repeat", "switch")


def measures(scene, paths):
    box, goal = (scene["objects"][k]["position_m"] for k in ("box", "goal"))
    yaw = scene["body_yaw_rad"]
    def lateral(a, b):
        return (b[1]-a[1])*math.cos(yaw)-(b[0]-a[0])*math.sin(yaw)
    data = {}
    for side in SIDES:
        hand = scene["sites"][side+".hand"]["position_m"]
        points = paths[side]
        if not points:
            continue
        flank, above, rear = points[:3]
        data[side] = dict(approach=round(1000*(math.dist(hand, flank)+math.dist(flank, above)), 2),
                          box=round(1000*math.dist(hand, box), 2),
                          rear=round(1000*abs(lateral(hand, rear)), 2))
    return dict(hands=data, stroke_y_mm=round(1000*lateral(box, goal), 2))


def source(side):
    return side+".hand.sweep(box,goal)"


def geometry(tree):
    paths = {}
    for side in SIDES:
        try:
            plan = compile_rcl(expand(source(side), tree))
            points = plan["steps"][0]["do"][0]["points"]
            paths[side] = [p["position_m"] for p in points]
        except RCLError:
            paths[side] = []
    return paths, measures(tree["scene"], paths)


def predictors(feat):
    hands = feat["hands"]
    choice = dict(left="left", right="right")
    for key in GEOMETRY[:-1]:
        choice[key] = min(SIDES, key=lambda side: hands.get(side, {}).get(key, math.inf))
    choice["side"] = "right" if feat["stroke_y_mm"] > 0 else "left"
    return choice


def actions(side, probe):
    other = "right" if side == "left" else "left"
    return {"one": [side], "repeat": [side, side], "switch": [side, other]}[probe]


def play(sim, seed, side, probe):
    sim.reset(seed)
    start = sim.observe()
    timeline = []
    for name in actions(side, probe)+[None]:
        tree = sim.observe()
        dt = tree["scene"]["remaining_ms"]
        if not dt:
            break
        if name and dt < sim.catalog()["calls"][name+".hand.sweep"]["ms"]:
            continue
        raw = source(name) if name else f"wait_ms({dt})"
        receipt = sim.run(f"probe-{len(timeline)}", tree["snapshot"], raw, syntax=COMPACT)
        o = sim.episode.summary()
        timeline.append(dict(source=raw, ms=receipt["elapsed_ms"], status=receipt["status"],
                             error=receipt.get("error", {}).get("code"), left=o["left_contact_ticks"],
                             right=o["right_contact_ticks"], position=o["final_box_m"], tick=o["ticks"]))
    return start["scene"], dict(timeline=timeline, outcome=sim.episode.summary())


def measure(job):
    from rcl.sim import Humanoid
    robot, cal, seeds = job
    conf = options(cal, "parked")
    data = []
    with Humanoid("push", robot, seeds[0], **conf) as sim:
        for seed in seeds:
            row = {}
            for probe in PROBES:
                row[probe] = {}
                for side in SIDES:
                    scene, row[probe][side] = play(sim, seed, side, probe)
                    if "start" not in row:
                        row["start"] = scene
                    require(scene == row["start"], "Counterfactuals require the same reset")
            sim.reset(seed)
            paths, features = geometry(sim.observe())
            data.append(dict(robot=robot, seed=seed, paths=paths, features=features,
                             calibration=fingerprint(conf), **row))
    del sim
    gc.collect()
    return data


def compute(cal, workers):
    jobs = [(robot, cal[robot], SEEDS[i:i+10]) for robot in ROBOTS for i in range(0, len(SEEDS), 10)]
    rows = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for batch in pool.map(measure, jobs):
            rows.extend(batch)
            print(len(rows)*6, "fixed-arm rollouts", flush=True)
    return rows


def matched(trial):
    previous = dict.fromkeys(SIDES, 0)
    touched = False
    for step in trial["timeline"]:
        if ".hand." in step["source"]:
            side = step["source"].split(".")[0]
            touched |= step[side] > previous[side]
        previous = step
    return bool(touched and strict(trial["outcome"]))


def validate(rows, cal):
    require([(r["robot"], r["seed"]) for r in rows] == [(r, s) for r in ROBOTS for s in SEEDS], "Wrong probes")
    for r in rows:
        require(r["calibration"] == fingerprint(options(cal[r["robot"]], "parked")) and
                r["features"] == measures(r["start"], r["paths"]), "Calibration or distances changed")
        for probe in PROBES:
            for name in SIDES:
                tr = r[probe][name]
                log, o = tr["timeline"], tr["outcome"]
                prefix = actions(name, probe)
                require(o["ticks"]*20 == sum(t["ms"] for t in log) and o["seed"] == r["seed"] and
                        o["initial_box_m"] == r["start"]["objects"]["box"]["position_m"] and
                        o["goal_m"] == r["start"]["objects"]["goal"]["position_m"] and
                        (o["terminated"] or o["truncated"]) and log and
                        log[0]["source"] == source(name) and log[-1]["position"] == o["final_box_m"],
                        "Wrong physical outcome")
                tick = 0
                for i, t in enumerate(log):
                    kind = t["source"]
                    if kind.startswith("wait_ms"):
                        require(i == len(log)-1 and kind == f"wait_ms({10000-20*tick})", "Wrong hold")
                    else:
                        require(i < len(prefix) and kind == source(prefix[i]), "Unexpected movement")
                    tick += t["ms"]//20
                    require(tick == t["tick"], "Unexpected clock")


def scores(rows, probe, rule):
    subset = [r for r in rows if not r[probe]["left"]["outcome"]["started_in_goal"]]
    both = [r[probe] for r in subset]
    selected = [r[probe][predictors(r["features"])[rule]] for r in subset]
    return dict(n=len(selected), wins=sum(map(matched, selected)),
                drops=sum(t["outcome"]["dropped"] for t in selected),
                left=sum(predictors(r["features"])[rule] == "left" for r in subset),
                possible=sum(any(matched(t) for t in p.values()) for p in both),
                exclusive=sum(matched(p["left"]) != matched(p["right"]) for p in both))


def summarize(rows, cal):
    validate(rows, cal)
    data, lookup = [], {}
    for split, seeds in SPLITS.items():
        for robot in ROBOTS:
            use = [r for r in rows if r["robot"] == robot and r["seed"] in seeds]
            for probe in PROBES:
                for rule in (*SIDES, *GEOMETRY):
                    item = dict(split=split, robot=robot, probe=probe, rule=rule, **scores(use, probe, rule))
                    data.append(item)
                    lookup[split, robot, probe, rule] = item

    def rank(rule):
        cases = [lookup["fit", robot, "one", rule] for robot in ROBOTS]
        return -sum(r["wins"] for r in cases), sum(r["drops"] for r in cases), rule
    best = min(GEOMETRY, key=rank)
    ref, actual = [], []
    for robot in ROBOTS:
        constants = [lookup["check", robot, "one", k] for k in SIDES]
        ref.append(min(constants, key=lambda s: (-s["wins"], s["drops"])))
        actual.append(lookup["check", robot, "one", best])
    gain = sum(b["wins"]-a["wins"] for a, b in zip(ref, actual))
    ok = gain >= 4 and all(b["drops"] <= a["drops"] and b["wins"] >= a["wins"] for a, b in zip(ref, actual))
    return table(data), dict(best=best, constants=ref, selected=actual, supported=ok, gain=gain,
                             records=fingerprint(rows))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("run", "audit", "replay"))
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--workers", type=int, default=3)
    args = p.parse_args()
    root = args.root
    cal = read_json(root/"layout-policy.json")["settings"]
    archive = root/"sides.jsonl.gz"
    if args.mode == "run":
        rows = compute(cal, args.workers)
        save_rows(archive, rows)
        csv, results = summarize(rows, cal)
        save(root/"sides.json", results)
        with (root/"sides.csv").open("x") as f:
            f.write(csv)
    else:
        rows = list(read(archive))
        csv, results = summarize(rows, cal)
        require(csv == (root/"sides.csv").read_text() and results == read_json(root/"sides.json"), "Probe drift")
        if args.mode == "replay":
            require(rows == compute(cal, args.workers), "Physical replay failed")
    print(results)


if __name__ == "__main__":
    main()
