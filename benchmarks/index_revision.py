"""Measure the physical effects of replacing an index-pad command in progress."""

import argparse
import gzip
import json
import math
import statistics
from pathlib import Path

from rcl.compact import COMPACT
from rcl.language import DIRECTIONS
from rcl.receipt import verify_revision, verify_success

ROOT = Path(__file__).resolve().parents[1] / "results/fingers"
SPLITS = {"development": range(63700, 63706), "test": range(63720, 63738)}
POLICIES = ("group", "tick")
CUTS = (1, 8, 16, 24, 32, 40)
MOVES = (("up", "down", 10), ("down", "up", 10), ("away_from_middle", "away_from_middle", 6))
PADS = ("left.hand.index", "right.hand.index")


def require(ok, text):
    if not ok:
        raise ValueError(text)


def source(case, ms=800):
    left, right, mm = MOVES[case]
    return (f"parallel(left.hand.index.move_mm({left},{mm},{ms}ms),"
            f"right.hand.index.move_mm({right},{mm},{ms}ms))\nleft.hand.index.curl_pct(40,800ms)")


def success(robot, key, code):
    before = robot.observe()
    receipt = robot.run(key, before["snapshot"], code, syntax=COMPACT)
    verify_success(before, code, receipt, robot.observe(), request_id=key, syntax=COMPACT)


def record(robot, seed, case, policy, cut, version):
    robot.reset(seed)
    require(robot.revise(version), "Expected a fresh instruction")
    success(robot, "stand", "body.stand(2000ms)")
    before = robot.observe()
    pads = [robot.pads[name] for name in PADS]
    axes = [p.frame().T.tolist() for p in pads]

    def sample():
        return [robot.episode.support(robot.u), *(p.position().tolist() for p in pads)]

    frames = [sample()]

    def measure(h, plans):
        frames.append(sample())
        if cut is not None and len(frames) == 1 + cut:
            require(h.revise(version + 1), "Missed instruction change")

    token, code = before["snapshot"], source(case)
    require(robot.check(token, code, syntax=COMPACT)["status"] == "valid", "Preflight failed")
    robot.on_tick = measure
    try:
        receipt = robot.run("pair", token, code, syntax=COMPACT)
        after = robot.observe()
        elapsed = receipt["elapsed_ms"]
        require(len(frames) == 1 + elapsed // 20 and after["snapshot"] == receipt["after"]
                and after["instruction_revision"] == version + int(cut is not None), "Wrong time or revision")
        require(robot.run("pair", token, code, syntax=COMPACT) == receipt and robot.observe() == after,
                "Retry changed the robot")
        if receipt["status"] == "succeeded":
            verify_success(before, code, receipt, after, request_id="pair", syntax=COMPACT)
        elif receipt["status"] == "interrupted":
            verify_revision(before, code, receipt, after, request_id="pair", syntax=COMPACT)
        if elapsed < 1600:
            success(robot, "hold", f"wait_ms({1600-elapsed})")
    finally:
        robot.on_tick = None
    error = receipt.get("error", {})
    return dict(seed=seed, code=code, policy=policy, cut=cut, ms=elapsed, status=receipt["status"],
                error=error.get("code"), step=error.get("step"), reports=receipt["reports"],
                axes=axes, frames=frames)


def measure(split):
    from rcl.sim import Humanoid

    result = []
    for policy in POLICIES:
        with Humanoid("stand", "h1hand", fingertips=True, finger_names=True,
                      interrupt_pads=policy == "tick") as robot:
            for i, seed in enumerate(SPLITS[split]):
                for cut in (None, *CUTS):
                    result.append(record(robot, seed, i % 3, policy, cut, 2 * len(result) + 1))
                print(policy, seed, len(result), flush=True)
    return result


def vector(value):
    return (isinstance(value, list) and len(value) == 3 and
            all(type(x) in (int, float) and math.isfinite(x) for x in value))


def check_pads(row, case, ticks, partial, *, duration=800, allow_miss=False):
    frames, reports, axes = row["frames"], row["reports"], row["axes"]
    require(len(axes) == 2 and len(reports) == (3 if row["cut"] is None else 2), "Unexpected report count")
    for i, path in enumerate(PADS):
        report, rotation = reports[i], axes[i]
        direction = MOVES[case][i] if case < 2 else ("right", "left")[i]
        distance = MOVES[case][2] / 1000
        goal = [x * distance for x in DIRECTIONS[direction]]
        require(len(rotation) == 3 and all(vector(v) for v in rotation), "Missing palm axes")
        delta = [b - a for a, b in zip(frames[0][i+1], frames[ticks][i+1], strict=True)]
        actual = [sum(x * d for x, d in zip(axis, delta, strict=True)) for axis in rotation]
        error = math.dist(actual, goal)
        command = dict(target=path, op="move", direction=direction, frame="hand", distance_m=distance, ms=duration)
        completed = "failed" if allow_miss and error > 0.0015 else "succeeded"
        require(report["action"] == command and report["step"] == 0 and report["unit"] == "m"
                and report["goal"] == goal and vector(report["actual"])
                and math.dist(report["actual"], actual) < 1e-10 and report["tolerance"] == 0.0015
                and abs(report["error"] - error) < 1e-10
                and report["status"] == ("interrupted" if partial else completed)
                and (partial or allow_miss or error <= 0.0015), "Inconsistent movement report")
    if row["cut"] is None:
        last = reports[2]
        require(last["step"] == 1 and last["action"] == dict(op="curl", target=PADS[0], fraction=0.4, ms=800)
                and last["status"] == "succeeded" and last["goal"] == 0.4 and last["unit"] == "fraction"
                and abs(last["error"] - abs(last["actual"] - 0.4)) < 1e-10
                and last["error"] <= last["tolerance"] == 0.08, "Missing control curl")


def drift(row, window=40):
    cut, frames = row["cut"], row["frames"]
    return 1000 * max(math.dist(frames[cut][i], frame[i])
                      for frame in frames[cut:cut+window+1] for i in (1, 2))


def summarize(rows):
    distances = [drift(r) for r in rows]
    lag = [r["ms"] - r["cut"] * 20 for r in rows]
    return dict(n=len(rows), within=sum(d <= 1.5 for d in distances),
                lost_support=sum(any(f[0] != "both" for f in row["frames"]) for row in rows),
                median_lag_ms=statistics.median(lag), max_lag_ms=max(lag),
                median_mm=round(statistics.median(distances), 6), max_mm=round(max(distances), 6))


def audit(rows, split):
    seeds = SPLITS[split]
    require(len(rows) == 2 * len(seeds) * (len(CUTS) + 1), "Incomplete experiment")
    controls, samples = {}, {key: [] for key in POLICIES}
    schedule = ((policy, i, seed, cut) for policy in POLICIES
                for i, seed in enumerate(seeds) for cut in (None, *CUTS))
    for row, (policy, i, seed, cut) in zip(rows, schedule, strict=True):
        require((row["policy"], row["seed"], row["cut"], row["code"]) ==
                (policy, seed, cut, source(i % 3)), "Unexpected trial")
        frames = row["frames"]
        require(len(frames) == 81 and all(len(f) == 3 and f[0] in ("left", "right", "both", "unknown")
                                         and vector(f[1]) and vector(f[2]) for f in frames), "Bad measurements")
        control = controls.setdefault(seed, row)
        require(row["axes"] == control["axes"], "Different hand axes")
        ticks = cut if policy == "tick" and cut else 40
        check_pads(row, i % 3, ticks, ticks < 40)
        if cut is None:
            require(row["status"] == "succeeded" and row["ms"] == 1600
                    and row["step"] is None and row["error"] is None and frames == control["frames"]
                    and row["reports"] == control["reports"], "Unchanged program differs")
            continue
        require(row["ms"] == ticks * 20 and row["status"] == "interrupted"
                and row["error"] == "STALE" and row["step"] == int(ticks == 40), "Incorrect stopping time")
        require(frames[:ticks+1] == control["frames"][:ticks+1], "Changed trajectory before signal")
        if ticks == 40:
            require(row["reports"] == control["reports"][:2], "Lost completed group")
        samples[policy].append(row)

    gains = losses = 0
    for old, new in zip(*samples.values(), strict=True):
        if old["cut"] == 40:
            require(old["frames"] == new["frames"], "Changed trajectory at the group boundary")
        gains += drift(old) > 1.5 >= drift(new)
        losses += drift(old) <= 1.5 < drift(new)
    return dict(split=split, controls_per_policy=len(controls), gains=gains, losses=losses,
                overall={key: summarize(data) for key, data in samples.items()},
                by_cut_ms={str(cut*20): {key: summarize([r for r in data if r["cut"] == cut])
                                          for key, data in samples.items()} for cut in CUTS})


def encode(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def experiment(name, description, run, check):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("action", choices=("measure", "audit", "replay"))
    parser.add_argument("--development", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    split = "development" if args.development else "test"
    path = args.out or ROOT / f"{name}-{split}.json.gz"
    if args.action == "measure":
        rows = run(split)
        summary = check(rows, split)
        with path.open("xb") as output:
            output.write(gzip.compress(encode(rows), mtime=0))
    else:
        data = gzip.decompress(path.read_bytes())
        summary = check(json.loads(data), split)
        if args.action == "replay":
            require(encode(run(split)) == data, "Replay measurements changed")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    experiment("revision", __doc__, measure, audit)
