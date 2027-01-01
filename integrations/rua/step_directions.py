"""Test references to a measured landing across two feet and two directions on G1."""

import argparse
import json
from pathlib import Path

from benchmarks.walking import read, require, save
from rcl.step_reference import from_landing

from . import walking as w
from .contact.inference import Inference

DEV = range(63600, 63608)
TEST = range(63616, 63648)
METHODS = ("paths", "peers", "relative", "peers_fixed", "relative_fixed")
PAIRS = (("paths", "peers"), ("peers", "relative"), ("peers", "peers_fixed"),
         ("peers_fixed", "relative_fixed"), ("relative", "relative_fixed"),
         ("paths", "relative"), ("paths", "relative_fixed"))
ALTERNATE = {
    "en": {
        "hold": "Do not take another step. Stay put on both feet for five seconds.",
        "extend": "With the foot that landed, repeat the step in the same direction, just as far.",
        "return": "Move the foot that landed the same distance in the opposite direction.",
        "match": "Switch feet and repeat the direction and length of the first step.",
        "mirror": "Use the other foot. Reverse the direction but keep the step length.",
    },
    "zh": {
        "hold": "不再迈步，双脚在原地站五秒。",
        "extend": "刚落地的脚沿原方向再走一步，步长不变。",
        "return": "刚落地的脚朝相反方向迈一步，距离照旧。",
        "match": "换脚再走一步，方向和距离都不变。",
        "mirror": "用另一只脚反向迈一步，步长不变。",
    },
}


def scenario(seed):
    require(seed in DEV or seed in TEST, "Unknown reference start")
    i = seed - (DEV.start if seed in DEV else TEST.start)
    return dict(seed=seed, language="zh" if i & 4 else "en",
                side=w.FEET[i & 1], direction=w.WAYS[(i >> 1) & 1],
                mm=40 if seed in DEV else 50 if i & 8 else 30,
                wording="alternate" if i & 16 else "original")


def schedule(case):
    for i, change in enumerate(w.CHANGES):
        for reverse in (False, True):
            n = (case["seed"] + i + reverse) % len(METHODS)
            for method in METHODS[n:] + METHODS[:n]:
                yield change, reverse, method


def menus(tree, landing):
    """The lengths, feet and directions are independent of the requested continuation."""
    result = {}
    options = w.calls(tree) + [w.WAIT]
    for reverse in (False, True):
        ordered = options[::-1] if reverse else options
        result[reverse, "paths"] = (None, ordered)
        for fixed in (False, True):
            ref = landing.offer(tree, ordered, same_distance=fixed)
            sources = [value for _, value in ref.peers.choices]
            suffix = "_fixed" if fixed else ""
            result[reverse, "peers"+suffix] = (ref.peers, sources)
            result[reverse, "relative"+suffix] = (ref, sources)
    return result


def follow_ups(case, pair):
    tree = pair["after"]
    report, = pair["receipt"]["reports"]
    landing = from_landing(pair["before"], pair["source"], pair["receipt"], tree, request_id="pair")
    catalog = menus(tree, landing)

    def choose(change, reverse, method):
        binding, options = catalog[reverse, method]
        state = json.loads(w.prompt(case, tree, change=change, reverse=reverse, report=report)[0])
        if case["wording"] == "alternate":
            state["request"] = ALTERNATE[case["language"]][change]
        if binding:
            del state["available"]
            state.update(binding.describe())
        return json.dumps(state, ensure_ascii=False, separators=(",", ":")), binding, options

    return choose


def episode(env, agent, seed):
    return w.episode(env, agent, seed, scenario=scenario, schedule=schedule, offers=follow_ups)


def inspect(row, seed):
    return w.inspect(row, seed, scenario=scenario, schedule=schedule, offers=follow_ups)


def summarize(rows, scores):
    result, passed, complete = w.counts(rows, scores, METHODS)
    stops, faults = {}, {}
    for method in METHODS:
        stops[method] = {(r["case"]["seed"], d["reverse"]) for r in rows for d in r["decisions"]
                         if d["method"] == method and d["change"] == "hold" and d["code"] not in (None, w.WAIT)}
        faults[method] = {(seed, c, rev) for seed, cells in scores.items()
                          for (c, rev, m), v in cells.items() if m == method and v == "fault"}
        result[method].update(
            steps_after_hold_request=len(stops[method]),
            by_wording={k: sum(scenario(s)["wording"] == k for s, _ in passed[method])
                        for k in ("original", "alternate")},
        )
    pairs = {}
    for a, b in PAIRS:
        retained = all(result[b][field][key] >= count for field in ("by_language", "by_wording")
                       for key, count in result[a][field].items())
        delta = dict(gained=len(passed[b] - passed[a]), lost=len(passed[a] - passed[b]),
                     lost_starts=len(complete[a] - complete[b]),
                     lost_holds=sum(c == "hold" for _, c in passed[a] - passed[b]),
                     new_steps_after_hold_request=len(stops[b] - stops[a]),
                     new_faults=len(faults[b] - faults[a]))
        delta["eligible"] = (delta["gained"] > delta["lost"] and retained and
                             not any(delta[k] for k in ("lost_starts", "lost_holds",
                                                         "new_steps_after_hold_request", "new_faults")))
        pairs[a+"_to_"+b] = delta
    result["comparisons"] = pairs
    return result


def summary(rows):
    scores = {row["case"]["seed"]: inspect(row, row["case"]["seed"]) for row in rows}
    return summarize(rows, scores)


def audit(path, seeds, env=None):
    rows = list(read(path))
    require([r["case"]["seed"] for r in rows] == list(seeds), "Expected every case once in seed order")
    result = summary(rows)
    if env is not None:
        for row in rows:
            w.replay(env, row)
            print("Replayed", row["case"]["seed"], flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "audit", "replay"))
    parser.add_argument("--development", action="store_true")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    seeds, suffix = (DEV, "dev") if args.development else (TEST, "test")
    path = args.out or w.ROOT / f"directions-{suffix}.jsonl.gz"
    if args.action == "audit":
        result = audit(path, seeds)
    else:
        from rcl.sim.backend import create

        with create("g1", "stand") as env:
            if args.action == "run":
                with Inference(args.model) as agent:
                    def rows():
                        for seed in seeds:
                            row = episode(env, agent, seed)
                            scores = inspect(row, seed)
                            print(seed, sum(v == "correct" for v in scores.values()),
                                  len(row["executions"]), flush=True)
                            yield row
                    save(path, rows())
            result = audit(path, seeds, env if args.action == "replay" else None)
    print(json.dumps(result, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
