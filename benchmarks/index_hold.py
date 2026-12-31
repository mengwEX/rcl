"""Test residual motion at the exact boundary between a pad move and a wait."""

import math
import statistics

from rcl.compact import COMPACT
from rcl.receipt import verify_revision, verify_success

from .index_revision import (
    PADS,
    check_pads,
    drift,
    experiment,
    record,
    require,
    source,
    success,
    vector,
)

SEEDS = {"development": range(63700, 63706), "test": range(63740, 63758)}
POLICIES = ("ordinary", "hold")
DURATIONS = (600, 800, 1600)


def trial(h, seed, case, ms, policy, version):
    if not ms:  # Unchanged program, including an immediate 800 ms curl.
        return record(h, seed, case, policy, None, version)
    h.reset(seed)
    require(h.revise(version), "Expected new request")
    success(h, "ready", "body.stand(2000ms)")
    state, code = h.observe(), source(case, ms)
    pads = [h.pads[path] for path in PADS]
    axes = [p.frame().T.tolist() for p in pads]
    ticks = ms // 20
    frames = []

    def sample(robot, plans):
        frames.append([robot.episode.support(robot.u), *(p.position().tolist() for p in pads)])
        if len(frames) == ticks + 1:
            require(robot.revise(version + 1), "Signal ignored")

    sample(h, [])
    h.on_tick = sample
    try:
        receipt = h.run("pair", state["snapshot"], code, syntax=COMPACT)
        after = h.observe()
        require(len(frames) == ticks + 1 and receipt["elapsed_ms"] == ms and after["snapshot"] == receipt["after"]
                and after["instruction_revision"] == version + 1, "Wrong boundary")
        require(h.run("pair", state["snapshot"], code, syntax=COMPACT) == receipt and h.observe() == after,
                "Changed on retry")
        if receipt["status"] == "interrupted":
            verify_revision(state, code, receipt, after, request_id="pair", syntax=COMPACT)
        success(h, "short", "wait_ms(200)")
        require(len(frames) == ticks + 11, "Unexpected short wait")
        success(h, "long", "wait_ms(1400)")
        require(len(frames) == ticks + 81, "Unexpected long wait")
        ready = h.observe()
        curl = code.splitlines()[1]
        final = h.run("new", ready["snapshot"], curl, syntax=COMPACT)
        if final["status"] == "succeeded":
            verify_success(ready, curl, final, h.observe(), syntax=COMPACT, request_id="new")
    finally:
        h.on_tick = None
    return dict(seed=seed, code=code, policy=policy, cut=ticks, ms=ms, status=receipt["status"],
                error=receipt["error"]["code"], step=receipt["error"]["step"], reports=receipt["reports"],
                axes=axes, frames=frames, curl=final["reports"], curl_status=final["status"])


def schedule(split):
    for policy in POLICIES:
        for seed in SEEDS[split]:
            for case in range(3):
                for ms in (0, *DURATIONS):
                    yield policy, seed, case, ms


def measure(split):
    from rcl.sim import Humanoid

    rows = []
    for mode in POLICIES:
        with Humanoid("stand", "h1hand", fingertips=True, finger_names=True, interrupt_pads=True,
                      hold_pads=mode == "hold") as h:
            for policy, seed, case, ms in schedule(split):
                if mode == policy:
                    rows.append(trial(h, seed, case, ms, policy, 2 * len(rows) + 1))
                    if case == 2 and ms == DURATIONS[-1]:
                        print(mode, seed, len(rows), flush=True)
    return rows


def check(row, case, ms):
    reports = row["reports"]
    require(all(len(f) == 3 and f[0] in ("left", "right", "both", "unknown")
                and vector(f[1]) and vector(f[2]) for f in row["frames"]), "Invalid sample")
    if not ms:
        require(row["cut"] is None and row["status"] == "succeeded" and row["ms"] == 1600
                and len(row["frames"]) == 81, "Failed unchanged control")
        check_pads(row, case, 40, False)
        return
    ticks = ms // 20
    require(row["cut"] == ticks and row["ms"] == ms and len(row["frames"]) == ticks + 121, "Invalid timing")
    check_pads(row, case, ticks, False, duration=ms, allow_miss=True)
    passed = all(r["status"] == "succeeded" for r in reports)
    require((row["status"], row["error"], row["step"]) ==
            (("interrupted", "STALE", 1) if passed else ("failed", "OUT_OF_TOLERANCE", 0)), "Unexpected receipt")
    curl, = row["curl"]
    require(curl["action"] == dict(op="curl", target=PADS[0], fraction=0.4, ms=800) and curl["step"] == 0
            and curl["unit"] == "fraction" and curl["goal"] == 0.4 and 0 <= curl["actual"] <= 1
            and math.isclose(abs(curl["actual"] - 0.4), curl["error"]) and curl["tolerance"] == 0.08
            and curl["status"] == row["curl_status"] == ("succeeded" if curl["error"] <= 0.08 else "failed"),
            "Wrong curl after wait")


def counts(rows):
    stats = dict(n=len(rows), missed_move=sum(r["status"] != "interrupted" for r in rows),
                 missed_curl=sum(r["curl_status"] != "succeeded" for r in rows),
                 lost_support=sum(any(f[0] != "both" for f in r["frames"]) for r in rows))
    for ticks in (40, 80):
        values = [drift(r, ticks) for r in rows]
        stats[str(ticks*20)] = dict(within=sum(r["status"] == "interrupted" and d <= 1.5
                                                 for r, d in zip(rows, values, strict=True)),
                                     median_mm=round(statistics.median(values), 6), max_mm=round(max(values), 6))
    return stats


def audit(rows, split):
    old, samples = {}, {key: [] for key in POLICIES}
    for row, (policy, seed, case, ms) in zip(rows, schedule(split), strict=True):
        require((row["policy"], row["seed"], row["code"]) == (policy, seed, source(case, ms or 800)),
                "Unexpected condition")
        check(row, case, ms)
        prior = old.setdefault((seed, case, ms), row)
        if not ms:
            require(dict(row, policy=prior["policy"]) == prior, "Immediate curl changed")
            continue
        end = row["cut"] + 1
        require(row["axes"] == prior["axes"] and row["frames"][:end] == prior["frames"][:end]
                and row["reports"] == prior["reports"], "Changed before the wait")
        samples[policy].append(row)
    def compare(data):
        result = {name: counts(group) for name, group in data.items()}
        pairs = list(zip(*data.values(), strict=True))
        result["gains"] = sum(drift(a) > 1.5 >= drift(b) and a["status"] == "interrupted" for a, b in pairs)
        result["losses"] = sum(drift(a) <= 1.5 < drift(b) and a["status"] == "interrupted" for a, b in pairs)
        result["new_curl_misses"] = sum(a["curl_status"] == "succeeded" and b["curl_status"] != "succeeded"
                                        for a, b in pairs)
        result["new_support_losses"] = sum(all(f[0] == "both" for f in a["frames"]) and
                                           any(f[0] != "both" for f in b["frames"]) for a, b in pairs)
        return result

    return dict(split=split, controls=len(SEEDS[split])*3, overall=compare(samples),
                by_ms={str(ms): compare({name: [r for r in data if r["ms"] == ms] for name, data in samples.items()})
                       for ms in DURATIONS})


if __name__ == "__main__":
    experiment("hold", __doc__, measure, audit)
