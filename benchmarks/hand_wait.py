"""Recheck both G1 hand sites and their attitudes during an ordinary RCL wait."""

import argparse
import json
import math
from contextlib import ExitStack
from itertools import product
from pathlib import Path
from statistics import median

from rcl.compact import COMPACT
from rcl.pose import angle, unit
from rcl.receipt import verify_success, verify_wait

from .walking import dispatch, equal, read, require, save

DEV = range(65200, 65204)
NEW = range(65440, 65536)
SITES = ("left.hand", "right.hand")
DIRECTIONS = ("up", "down", "left", "right", "forward", "back")
VARIANTS = ("ordinary", "position", "pose")
READY = "body.stand(2000ms)"


def setup(seed):
    if seed in DEV:
        i = seed-DEV.start
        return {"seed": seed, "side": SITES[i % 2], "direction": DIRECTIONS[i//2], "mm": 24, "ms": 800, "wait": 800}
    require(seed in NEW, "Unknown hand wait")
    cases = list(product(SITES, DIRECTIONS, (16, 32), (640, 1000), (800, 2400)))
    side, direction, mm, ms, delay = cases[seed-NEW.start]
    return {"seed": seed, "side": side, "direction": direction, "mm": mm, "ms": ms, "wait": delay}


def sources(case):
    move = f"{case['side']}.move_mm({case['direction']},{case['mm']},{case['ms']}ms)"
    wait = f"wait_ms(400).wait_ms({case['wait']-400})"
    reverse = DIRECTIONS[DIRECTIONS.index(case["direction"]) ^ 1]
    return move, wait, f"{case['side']}.move_mm({reverse},12,800ms)"


def sample(bot):
    import mujoco
    import numpy as np

    u = bot.u
    points, rotations = {}, {}
    for path in SITES:
        site = u.data.site(path.replace(".", "_"))
        points[path] = site.xpos.tolist()
        q = np.empty(4)
        mujoco.mju_mat2Quat(q, site.xmat)
        rotations[path] = q[[1, 2, 3, 0]].tolist()
    return {"tick": bot.episode.ticks, "positions_m": points, "world_xyzw": rotations,
            "support": bot.episode.support(u), "upright": float(u.robot.torso_upright()),
            "height_m": float(u.robot.head_height())}


def run(host, seed):
    case = setup(seed)
    move, wait, follow = sources(case)
    group = {}
    for key in VARIANTS:
        # HumanoidBench allows one G1 Stand environment per process.
        # reset reconstructs the controller, episode and observation.
        host.hold_hands, host.hold_hand_poses = key == "position", key == "pose"
        host.reset(seed)
        ready = dispatch(host, READY, "ready")
        initial = dispatch(host, move, "initial")
        branch = {"ready": ready, "initial": initial}
        group[key] = branch
        if initial["receipt"]["status"] != "succeeded":
            continue
        series = [sample(host)]
        host.on_tick = lambda bot, _: series.append(sample(bot))
        try:
            step = dispatch(host, wait, "hold")
        finally:
            host.on_tick = None
        trace = {k: step["receipt"][k] for k in ("before", "after", "request_id")}
        branch.update(hold=step, sample_id=trace, readings=series)
        if step["receipt"]["status"] == "succeeded":
            branch["next"] = dispatch(host, follow, "next")
    return {"case": case, "variants": group}


def checked(step, source, identifier, start=None):
    before, receipt, after = step["before"], step["receipt"], step["after"]
    require(step["source"] == source and (start is None or equal(start, before)), "Unexpected source or origin")
    if receipt["status"] == "succeeded":
        verify_success(before, source, receipt, after, request_id=identifier, syntax=COMPACT)
        return True
    require(receipt["status"] in ("interrupted", "failed") and receipt["request_id"] == identifier
            and receipt["before"] == before["snapshot"] and receipt["after"] == after["snapshot"]
            and "error" in receipt, "Unexpected unsuccessful command")
    return False


def motion(values, times, scale, distance):
    largest = travel = backtracking = jump = 0.
    for site in SITES:
        samples = [item[values][site] for item in times]
        increments = [scale*distance(p, q) for p, q in zip(samples, samples[1:])]
        peak = max(scale*distance(samples[0], q) for q in samples)
        largest = max(largest, peak)
        travel = max(travel, sum(increments))
        backtracking = max(backtracking, sum(increments) - scale*distance(samples[0], samples[-1]))
        jump = max(jump, max(increments))
    return largest, travel, backtracking, jump


def finite(n):
    return type(n) in (int, float) and math.isfinite(n)


def measure(branch, wait):
    series = branch["readings"]
    step = branch["hold"]
    before, after = step["before"], step["after"]
    require(before["scene"]["tick_ms"] == 20 and len(series) == 1 + step["receipt"]["elapsed_ms"]//20,
            "Incomplete hand series")
    samples = []
    stable = True
    for tick, item in enumerate(series, start=before["scene"]["tick"]):
        require(type(item["tick"]) is int and item["tick"] == tick and item["world_xyzw"].keys() == set(SITES)
                and finite(item["height_m"]) and finite(item["upright"]) and -1.000001 <= item["upright"] <= 1.000001
                and item["support"] in ("both", "left", "right", "unknown"), "Unexpected hand or support reading")
        stable &= item["support"] == "both" and item["height_m"] >= 1.2 and item["upright"] >= .9
        for q in item["world_xyzw"].values():
            unit(q)
        if tick == before["scene"]["tick"]:
            require(equal(item["positions_m"], {k: before["scene"]["sites"][k]["position_m"] for k in SITES}),
                    "Changed initial hand sites")
        else:
            samples.append({"tick": tick, "positions_m": item["positions_m"]})
    for item, tree in [(series[0], before), (series[-1], after)]:
        node = next(n for n in tree["nodes"] if n["path"] == "body")
        require(node["state"]["support"] == item["support"] and equal(item["height_m"], tree["scene"]["head_height_m"]),
                "Conflicting support at the boundary")
    result = verify_wait(before, wait, step["receipt"], after, request_id="hold", syntax=COMPACT, paths=SITES,
                         trace={**branch["sample_id"], "samples": samples}, max_drift_m=.015)
    mm, length, excess, step_mm = motion("positions_m", series, 1000, math.dist)
    deg, arc, turn, step_deg = motion("world_xyzw", series, 180/math.pi, angle)
    require(math.isclose(mm, max(result["peak_m"].values())*1000, abs_tol=1e-8), "Conflicting peak")
    return {"mm": mm, "deg": deg, "total_mm": length, "total_deg": arc, "excess_mm": excess,
            "excess_deg": turn, "step_mm": step_mm, "step_deg": step_deg, "support": stable,
            "position": result["within_limit"], "orientation": deg <= 3.0}


def inspect(row, seed):
    case = setup(seed)
    group = row["variants"]
    require(row["case"] == case and tuple(group) == VARIANTS, "Changed hand study")
    move, wait, follow = sources(case)
    metrics = {}
    for name, item in group.items():
        for key in ("ready", "initial"):
            require(equal(item[key], group["ordinary"][key]), "Changed opening")
        require(checked(item["ready"], READY, "ready"), "Not ready")
        initial = checked(item["initial"], move, "initial", item["ready"]["after"])
        scores = metrics[name] = {"initial": initial, "held": False, "next": False, "passed": False}
        if not initial:
            require(set(item) == {"ready", "initial"}, "Wait after missed movement")
            continue
        require(equal(item["readings"][0], group["ordinary"]["readings"][0]), "Different wait origins")
        if not checked(item["hold"], wait, "hold", item["initial"]["after"]):
            require("next" not in item, "Continued after a failed wait")
            continue
        scores.update(measure(item, wait))
        scores["held"] = True
        scores["next"] = checked(item["next"], follow, "next", item["hold"]["after"])
        scores["passed"] = all(scores[k] for k in ("position", "orientation", "support", "next"))
    return metrics

def compare(values):
    result = {"cases": len(values)}
    for name in VARIANTS:
        rows = [v[name] for v in values]
        summary = result[name] = {k: sum(bool(r.get(k)) for r in rows)
                                  for k in ("initial", "held", "support", "position", "orientation", "next", "passed")}
        for metric in ("mm", "deg", "total_mm", "total_deg", "excess_mm", "excess_deg", "step_mm", "step_deg"):
            samples = [r[metric] for r in rows if r["held"]]
            summary[metric] = [round(fn(samples), 5) for fn in (median, max)] if samples else None
        if name != "pose":
            summary["vs_pose"] = {k: {"gained": sum(not v[name].get(k) and bool(v["pose"].get(k)) for v in values),
                                      "lost": sum(bool(v[name].get(k)) and not v["pose"].get(k) for v in values)}
                                  for k in ("support", "position", "orientation", "next", "passed")}
    return result


def audit(source, seeds, host=None):
    values = {}
    for seed, row in zip(seeds, read(source), strict=True):
        values[seed] = inspect(row, seed)
        if host is not None:
            require(equal(run(host, seed), row), f"Different hand replay at {seed}")
    return {"all": compare(list(values.values())),
            "wait_ms": {str(w): compare([t for s, t in values.items() if setup(s)["wait"] == w])
                        for w in sorted({setup(seed)["wait"] for seed in seeds})}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "audit", "replay"))
    parser.add_argument("--development", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    split, seeds = ("dev", DEV) if args.development else ("test", NEW)
    source = args.out or Path(__file__).resolve().parents[1]/"results"/"motion"/"hand-wait"/f"{split}.jsonl.gz"
    with ExitStack() as stack:
        host = None
        if args.action != "audit":
            from rcl.sim import Humanoid

            host = stack.enter_context(Humanoid("stand", "g1"))
        if args.action == "run":
            def episodes():
                for seed in seeds:
                    data = run(host, seed)
                    result = inspect(data, seed)
                    yield data
                    print(seed, [v["passed"] for v in result.values()], flush=True)
            save(source, episodes())
        print(json.dumps(audit(source, seeds, host if args.action == "replay" else None), allow_nan=False))


if __name__ == "__main__":
    main()
