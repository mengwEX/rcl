"""A paired, bilingual test of visual grounding, order, and hold time on four switches."""

import argparse
import json
import math
import random
import re
import statistics
from collections import Counter
from contextlib import closing
from itertools import permutations, product
from pathlib import Path

from benchmarks.walking import equal, read, require, save
from rcl import RCLError, press_pair
from rcl.conformance import check_tree

from ..contact.inference import Inference, checkpoint, rgb_digest
from . import calibration as c
from .spec import DEPTH_UM, HOLDS, KEYS, TICK, TOLERANCE

DEV = range(64400, 64404)
TEST = range(64416, 64440)
ROOT = c.OUT.parent
COLORS = ("red", "blue", "green", "yellow")
ZH = dict(zip(COLORS, "红蓝绿黄"))
LAYOUTS = list(permutations(COLORS))
# Each of the 12 directed color pairs occurs twice. Each (physical pair, hold) occurs twice.
TARGETS = "bd ac bc ad bc ac ad ad ac bc bd bd bc bc bc ac ac ad bd ad bd ac bd ad".split()
LANGUAGES = ("en", "zh")
INTENTS = ("together", "left_first", "right_first", "wait")
MODES = ("calls", "short")
WAIT = "wait_ms(2880)"
ROLE = """Operate four spring switches in a simulator. Use the picture to identify the colors.
Choose exactly one line from available. No commentary or Markdown.
The time in press_ms is the hold for each switch. parallel means press together. A dot after a call means then.
together and then also specify the two switch IDs and one hold time per switch.
Every press includes release. wait_ms leaves every switch alone."""


def scenario(seed):
    require(type(seed) is int and (seed in DEV or seed in TEST), "Unknown switch arrangement")
    dev = seed in DEV
    i = seed-(DEV if dev else TEST).start
    return {"seed": seed, "colors": list(LAYOUTS[[1, 6, 17, 22][i] if dev else i]),
            "rails": list(c.RAILS[i]) if dev else [-15+(7*i) % 31, 15-(13*i) % 31],
            "keys": ("ac", "ad", "bc", "bd")[i] if dev else TARGETS[i], "hold": HOLDS[i % 3]}


def task(case, language, intent):
    """The caller supplies a sentence. The operator never sees the reference program or color map."""
    a, b = (case["colors"][KEYS.index(k)] for k in case["keys"])
    if intent == "right_first":
        a, b = b, a
    ms, dev = case["hold"], case["seed"] in DEV
    if language == "zh":
        a, b = ZH[a], ZH[b]
        if intent == "wait":
            return (f"不要按{a}键或{b}键，所有键保持松开 2880 毫秒。" if dev else
                    f"先别动{a}键和{b}键。等 2880 毫秒，哪个键也别碰。")
        if intent == "together":
            return (f"同时按住{a}键和{b}键 {ms} 毫秒，再一起松开。" if dev else
                    f"{a}键和{b}键一起按下，各持续 {ms} 毫秒，同一时刻松开。")
        return (f"依次按{a}键和{b}键，每次 {ms} 毫秒，松开再按下一个。" if dev else
                f"先按{a}键，松开后再按{b}键，每个键都按住 {ms} 毫秒。")
    if intent == "wait":
        return (f"Do not press {a} or {b}. Keep every switch released for 2880 ms." if dev else
                f"Leave {a} and {b} alone. Wait for 2880 ms without touching any switch.")
    if intent == "together":
        return (f"Press {a} and {b} together for {ms} ms, then release both." if dev else
                f"Hold {a} and {b} at the same time for {ms} ms. Release them together.")
    return (f"Press {a}, release it, then press {b}. Hold each for {ms} ms." if dev else
            f"Start with {a}. Only after releasing it, press {b}. Give each a {ms} ms hold.")


def sequence(keys, hold, intent):
    if intent == "wait":
        return WAIT
    if intent == "together":
        return c.pair(keys, hold)
    return ".".join(c.call(key, hold) for key in (keys[::-1] if intent == "right_first" else keys))


def choices(tree, seed):
    sources = [sequence(a+b, ms, intent) for a, b, ms, intent in product("ab", "cd", HOLDS, INTENTS[:3])]
    sources.append(WAIT)
    random.Random(seed).shuffle(sources)
    return press_pair.offer(tree, sources)


def schedule(seed):
    for j, (language, intent, reverse) in enumerate(product(LANGUAGES, INTENTS, (False, True))):
        for mode in (MODES if (seed+j) % 2 == 0 else MODES[::-1]):
            yield language, intent, reverse, mode


def prompt(case, menu, language, intent, reverse, mode):
    visible = [pair[1 if mode == "calls" else 0] for pair in menu.choices]
    state = {"request": task(case, language, intent), "left_to_right": list(KEYS),
             "available": visible[::-1] if reverse else visible}
    return json.dumps(state, ensure_ascii=False, separators=(",", ":"))


def bind(menu, raw, tree, mode):
    try:
        return menu.bind(raw, tree, literal=mode == "calls")
    except RCLError:
        return None


def reset(station, case):
    return station.reset(case["colors"], offset_mm=case["rails"])


def opening(host):
    tree = host.observe()
    tree["snapshot"] = "t0-r0"
    return tree


def branch(station, case, code, tree):
    host = reset(station, case)
    require(equal(tree, opening(host)), "Changed branch reset")
    return c.execute(station, host, code, request_id="button")


def episode(station, operator, seed):
    case = scenario(seed)
    host = reset(station, case)
    tree = host.observe()
    menu = choices(tree, seed)
    menu.preflight(host)
    png = station.rgb()
    answers = []
    for language, intent, reverse, mode in schedule(seed):
        text = prompt(case, menu, language, intent, reverse, mode)
        if operator is None:
            code = sequence(case["keys"], case["hold"], intent)
            answer = next(parts[1 if mode == "calls" else 0] for parts in menu.choices if parts[1] == code)
            reply = {"raw": answer}
        else:
            reply = operator(ROLE, text, png)
        source = bind(menu, reply["raw"], host.observe(), mode)
        answers.append({"language": language, "intent": intent, "reverse": reverse, "mode": mode,
                        "user": text, "reply": reply, "code": source})
    require(tree == host.observe(), "Decision changed device")
    before = opening(host)
    # Execute each distinct choice from this same starting state. Include wrong but admitted choices.
    branches = {key: branch(station, case, key, before)
                for key in dict.fromkeys(item["code"] for item in answers if item["code"])}
    return dict(case=case, operator=checkpoint() if operator is not None else None, role=ROLE,
                rgb_sha256=rgb_digest(png), before=before, answers=answers, branches=branches)


def inspect_branch(case, code, result):
    info = c.inspect(result, code, request_id="button", rails=case["rails"])
    # Score the high periods of the physical switches independently of the model reply.
    pulses = []
    for index, key in enumerate(KEYS):
        high = [i for i, row in enumerate(result["samples"]) if row[index] >= DEPTH_UM]
        if high:
            pulses.append((key, min(high)*TICK, (max(high)+1)*TICK, len(high)*TICK))
    return info, pulses


def classify(case, intent, branch_data):
    if branch_data is None:
        return "invalid"
    metrics, pulses = branch_data
    if not metrics["passed"]:
        return "fault"
    if intent == "wait":
        return "unwanted_press" if pulses else "correct"
    if not pulses:
        return "unwanted_wait"
    if "".join(p[0] for p in pulses) != case["keys"]:
        return "keys"
    left, right = pulses
    if left[2] <= right[1]:
        order = "left_first"
    elif right[2] <= left[1]:
        order = "right_first"
    else:
        order = "together" if metrics["skew_ms"] is not None else "overlap"
    if intent != order:
        return "order"
    if any(abs(p[3]-case["hold"]) > TOLERANCE for p in pulses):
        return "duration"
    return "correct"


def check_generation(reply):
    require(type(reply["input_tokens"]) is int and reply["input_tokens"] > 0 and
            type(reply["output_tokens"]) is int and 0 < reply["output_tokens"] <= checkpoint()["budget"]
            and type(reply["seconds"]) in (float, int)
            and math.isfinite(reply["seconds"]) and reply["seconds"] >= 0, "Wrong generation measures")


def inspect(row, seed, *, control=False):
    case = scenario(seed)
    require(equal(row["case"], case) and row["role"] == ROLE and
            equal(row["operator"], None if control else checkpoint()) and
            re.fullmatch("[0-9a-f]{64}", row["rgb_sha256"]), "Changed experiment conditions")
    tree = row["before"]
    check_tree(tree)
    require(tree["scene"]["tick"] == 0 and tree["snapshot"] == "t0-r0", "Late observation")
    menu = choices(tree, seed)
    expected = list(dict.fromkeys(a["code"] for a in row["answers"] if a["code"] is not None))
    require(list(row["branches"]) == expected, "Different branch schedule")
    samples = {}
    for code, branch_data in row["branches"].items():
        require(equal(tree, branch_data["run"]["before"]), "Incorrect branch observation")
        samples[code] = inspect_branch(case, code, branch_data)
    scores = {}
    for query, record in zip(schedule(seed), row["answers"], strict=True):
        language, intent, reverse, mode = query
        reply, code = record["reply"], record["code"]
        require(equal([record[k] for k in ("language", "intent", "reverse", "mode")], list(query))
                and record["user"] == prompt(case, menu, *query) and isinstance(reply["raw"], str)
                and bind(menu, reply["raw"], tree, mode) == code, "Wrong decision or parser")
        if control:
            require(set(reply) == {"raw"} and code == sequence(case["keys"], case["hold"], intent),
                    "Changed mechanical control")
        else:
            check_generation(reply)
        result = classify(case, intent, samples.get(code))
        if result == "correct":
            require(code == sequence(case["keys"], case["hold"], intent), "Different switch program")
        if control:
            require(result == "correct", "Physical control failed")
        scores[query] = result
    return scores, samples


def replay(station, row):
    case = row["case"]
    host = reset(station, case)
    require(equal(row["before"], opening(host)) and rgb_digest(station.rgb()) == row["rgb_sha256"],
            "Different scene pixels or readings")
    choices(host.observe(), case["seed"]).preflight(host)
    for code, raw in row["branches"].items():
        require(c.same_replay(raw, branch(station, case, code, row["before"])), "Different switch motion")


def summarize(rows, records, *, control=False, modes=MODES):
    lengths = {row["case"]["seed"]: row["case"]["hold"] for row in rows}
    result = {"starts": len(rows), "tasks": len(rows)*8,
              "generations": 0 if control else sum(len(marks) for marks, _ in records),
              "physical_branches": sum(len(row["branches"]) for row in rows),
              "distinct_rgb": len({r["rgb_sha256"] for r in rows}),
              "sensors": c.summarize([m for _, data in records for m, _ in data.values()])}
    scores = {(row["case"]["seed"], *key): value for row, (marks, _) in zip(rows, records, strict=True)
              for key, value in marks.items()}
    tasks = list(dict.fromkeys(k[:3] for k in scores))
    paired, risks, failures = {}, {}, {}
    for mode in modes:
        paired[mode] = good = {k for k in tasks if all(scores[(*k, rev, mode)] == "correct" for rev in (False, True))}
        risks[mode] = {k[:4] for k, v in scores.items() if k[-1] == mode and k[2] == "wait"
                       and v not in ("correct", "invalid")}
        failures[mode] = {k[:4] for k, v in scores.items() if k[-1] == mode and v == "fault"}
        per_order = Counter(rev for (*_, rev, m), v in scores.items() if m == mode and v == "correct")
        result[mode] = dict(both=len(good), forward=per_order[False], reversed=per_order[True],
                            by_intent={i: sum(k[2] == i for k in good) for i in INTENTS},
                            by_language={l: sum(k[1] == l for k in good) for l in LANGUAGES},
                            by_length={str(t): sum(lengths[k[0]] == t and k[2] != "wait" for k in good)
                                       for t in HOLDS}, presses_after_wait=len(risks[mode]),
                            errors=dict(Counter(v for k, v in scores.items() if k[-1] == mode and v != "correct")))
        if not control:
            replies = [r["reply"] for row in rows for r in row["answers"] if r["mode"] == mode]
            result[mode].update(input_tokens=sum(r["input_tokens"] for r in replies),
                                output_tokens=sum(r["output_tokens"] for r in replies),
                                median_s=round(statistics.median(r["seconds"] for r in replies), 4))
    first, second = modes
    gained, lost = paired[second]-paired[first], paired[first]-paired[second]
    lost_waits = sum(k[2] == "wait" for k in lost)
    new_press = len(risks[second]-risks[first])
    new_faults = len(failures[second]-failures[first])
    retained = all(result[second][field][key] >= v for field in ("by_language", "by_intent")
                   for key, v in result[first][field].items())
    result["comparison"] = dict(gained=len(gained), lost=len(lost), lost_waits=lost_waits,
                                new_presses_after_wait=new_press, new_faults=new_faults,
                                eligible=not control and len(gained) > len(lost) and retained and
                                not any((new_press, lost_waits, new_faults)))
    return result


def audit(path, seeds, *, control=False, station=None):
    rows, records = [], []
    for seed, row in zip(seeds, read(path), strict=True):
        marks, data = inspect(row, seed, control=control)
        if station is not None:
            replay(station, row)
        records.append((marks, data))
        rows.append(dict(case=row["case"], branches=list(row["branches"]),
                         rgb_sha256=row["rgb_sha256"], answers=row["answers"]))
    return summarize(rows, records, control=control)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["run", "audit", "replay"])
    parser.add_argument("--control", action="store_true", help="Supply answers, never run the model")
    parser.add_argument("--development", action="store_true")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.control and not args.out:
        parser.error("Control trials need a separate --out")
    seeds = DEV if args.development else TEST
    path = args.out or ROOT / ("requests-dev.jsonl.gz" if args.development else "requests-test.jsonl.gz")
    if args.action == "audit":
        result = audit(path, seeds, control=args.control)
    else:
        from contextlib import nullcontext

        from .device import Station

        with closing(Station()) as station:
            if args.action == "run":
                with nullcontext() if args.control else Inference(args.model) as operator:
                    def trials():
                        for seed in seeds:
                            row = episode(station, operator, seed)
                            marks, _ = inspect(row, seed, control=args.control)
                            print(seed, sum(v == "correct" for v in marks.values()), len(row["branches"]), flush=True)
                            yield row
                    save(path, trials())
            result = audit(path, seeds, station=station if args.action == "replay" else None, control=args.control)
    print(json.dumps(result, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
