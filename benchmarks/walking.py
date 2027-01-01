"""Three measured G1 steps in 20 seconds. Independent of the upstream Stand score."""

import argparse
import gzip
import json
import math
from copy import deepcopy
from pathlib import Path

from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.receipt import verify_success

OUT = Path(__file__).resolve().parents[1] / "results" / "walking" / "g1.jsonl.gz"
SEEDS = range(63200, 63248)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def command(foot, direction, mm):
    return f"{foot}.foot.step_mm({direction},{mm})"


def plan(seed):
    # Three orders, each mirrored across foot, direction and four distances.
    pattern, index = divmod(seed-SEEDS.start, 16)
    side, other = ("left", "right")[::(-1 if index & 1 else 1)]
    forward, back = ("forward", "back")[::(-1 if index & 2 else 1)]
    mm = 20*(1+index//4)
    a, b = command(side, forward, mm), command(other, forward, mm)
    x, y = command(side, back, mm), command(other, back, mm)
    first, second, third = ((a, b, a), (a, x, b), (a, b, y))[pattern]
    return ("body.stand()", first+"\n"+second, third, "wait_ms(3800)")


def save(path, rows):
    path.parent.mkdir(exist_ok=True, parents=True)
    with gzip.GzipFile(filename=str(path), mode="xb", mtime=0) as stream:
        for row in rows:
            stream.write((json.dumps(row, allow_nan=False, ensure_ascii=False, separators=(",", ":"))+"\n").encode())


def read(path):
    with gzip.open(path, "rt", encoding="utf8") as stream:
        yield from map(json.loads, stream)


def equal(a, b):
    """Match a simulator replay, allowing small floating point differences only."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(equal(v, b[k]) for k, v in a.items())
    if isinstance(a, list):
        return len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
    return math.isclose(a, b, abs_tol=1e-8, rel_tol=1e-8) if type(a) is float else a == b


def dispatch(host, source, request, *, revision=False, live=None):
    """Check with real snapshot tokens, then give them stable names for replay."""
    from rcl.receipt import verify_revision

    before = host.observe()
    result = host.run(request, before["snapshot"], source, syntax=COMPACT)
    after = host.observe()
    if result["status"] == "succeeded":
        verify_success(before, source, result, after, request_id=request, syntax=COMPACT)
    elif revision and result["status"] == "interrupted":
        verify_revision(before, source, result, after, request_id=request, syntax=COMPACT)
    if live is not None:
        live.update(deepcopy(dict(before=before, source=source, receipt=result, after=after)))
    for name, scene in (("before", before), ("after", after)):
        require(result[name] == scene["snapshot"], "Unrelated snapshot")
        scene["snapshot"] = result[name] = f't{scene["scene"]["tick"]}-r{scene.get("instruction_revision", 0)}'
    return dict(before=before, source=source, receipt=result, after=after)


def run(env, seed):
    from rcl.sim.walking import G1Steps

    driver = G1Steps(env, seed)
    host = Adapter(driver)
    history = []
    for index, source in enumerate(plan(seed)):
        item = dispatch(host, source, f"walk{index}")
        history.append(item)
        if item["receipt"]["status"] != "succeeded":
            break
    return dict(seed=seed, history=history, diagnostics=driver.diagnostics,
                terminated=driver.episode.terminated, truncated=driver.episode.truncated)


def inspect(row, seed):
    require(type(row["seed"]) is int and row["seed"] == seed, "Incorrect start")
    end, steps = None, []
    for i, (source, item) in enumerate(zip(plan(seed), row["history"], strict=True)):
        before, result = item["before"], item["receipt"]
        require(item["source"] == source and before["robot"] == "g1-stand-v0", "Different robot or program")
        if i == 0:
            require(before["scene"]["tick"] == 0 and before["scene"]["tick_ms"] == 20, "Invalid reset")
        else:
            require(end == before, "Gaps between calls")
        end = item["after"]
        verify_success(before, source, result, end, request_id=f"walk{i}", syntax=COMPACT)
        steps.extend(r for r in result["reports"] if r["action"]["op"] == "step")
    require(len(steps) == len(row["diagnostics"]) == 3, "Incomplete stepping sequence")
    require(end["scene"]["tick"] == 1000 and end["scene"]["remaining_ms"] == 0
            and row["terminated"] is False and row["truncated"] is True
            and end["scene"]["head_height_m"] >= 1.20 and
            next(n for n in end["nodes"] if n["path"] == "body")["state"]["support"] == "both",
            "Standing hold did not finish")
    for s, d in zip(steps, row["diagnostics"]):
        require(0 < d["peak_normalized_command"] <= 1 and d["leg_margin_rad"] >= 0
                and d["stable_ms"] >= 200 and "foot_trace" in s, "Missing a driver bound or measured landing")
    return steps


def audit(path, env=None):
    steps, diagnostics = [], []
    for row, seed in zip(read(path), SEEDS, strict=True):
        steps.extend(inspect(row, seed))
        diagnostics.extend(row["diagnostics"])
        if env is not None:
            require(equal(row, run(env, seed)), f"Physics mismatch at {seed}")
    return dict(episodes=len(SEEDS), steps=len(steps), measured_ticks=len(steps)*250,
                peak_error_mm=1000*max(r["error"] for r in steps),
                peak_drift_mm=1000*max(r["landing"]["drift_m"] for r in steps),
                min_lift_mm=1000*min(max(s["lift_m"] for s in r["landing"]["swings"]) for r in steps),
                min_settle_ms=min(r["landing"]["settle_ms"] for r in steps),
                peak_normalized_command=max(d["peak_normalized_command"] for d in diagnostics),
                min_margin_rad=min(d["leg_margin_rad"] for d in diagnostics))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "audit", "replay"))
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    if args.action == "audit":
        summary = audit(args.out)
    else:
        from rcl.sim.backend import create
        with create("g1", "stand") as env:
            if args.action == "run":
                def rows():
                    for seed in SEEDS:
                        row = run(env, seed)
                        last = row["history"][-1]["receipt"]
                        print(seed, last["status"], last.get("error", {}), flush=True)
                        yield row
                save(args.out, rows())
            summary = audit(args.out, env if args.action == "replay" else None)
    print(json.dumps(summary, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
