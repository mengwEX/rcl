"""Mine interface failures on Fetch, then rerun the frozen model under bounded proposals."""

import argparse
import os
import re
from collections import Counter
from pathlib import Path

from rcl.compact import expand
from rcl.language import RCLError

from ..report import read, require
from ..rsi import fingerprint, read_json, save
from . import choices, fetch_calibration, fetch_trials
from .evidence import ROOT, usage
from .inference import Inference, checkpoint

TASKS = tuple(fetch_trials.SPLITS)
DEVELOP = [(task, s) for task in TASKS for s in range(*fetch_trials.SPLITS[task])]
NAMED = re.compile(r"\.reach_mm\(([a-z])")
LIMIT = 4


def diagnose(records):
    """Count exact failures and test one hypothetical overload offline. Never dispatch a rewrite."""
    result = {}
    for task in TASKS:
        rows = [r for r in records if r["task"] == task]
        events = [t for r in rows for t in r["turns"]]
        named, recovered, absent = 0, 0, 0
        for turn in events:
            tree, raw = turn["tree"], turn["generation"]["raw"]
            paths = {n["path"] for n in tree["nodes"]}
            absent += "tool.gripper." in raw and "tool.gripper" not in paths
            if NAMED.search(raw) and turn["check"]["status"] == "rejected":
                named += 1
                try:
                    expand(NAMED.sub(r".offset_mm(\1", raw), tree)
                except RCLError:
                    continue
                recovered += 1
        result[task] = dict(**usage(rows), absent_gripper=absent, named_reach=named,
                            overload_would_compile=recovered)
    return result


def statistics(rows):
    return dict(wins=[r["seed"] for r in rows if r["outcome"]["strict"]],
                drops=[r["seed"] for r in rows if r["outcome"]["dropped"]], **usage(rows))


def nominate(rows, tried):
    counts = Counter()
    for r in rows:
        o = r["outcome"]
        if o["strict"] or o["initial_m"] < 0.05:
            continue
        if o["used"] and not o["touched"]:
            counts["state"] += 1
        if o["touched"] and not o["success"]:
            counts["state"] += 1
        if r["task"] == "pick" and o["used"] and (not o["lifted"] or o["success"]):
            counts["contact"] += 1
        for t in r["turns"]:
            code = t["check"].get("error", {}).get("code")
            raw = t["generation"]["raw"]
            if code in ("ARITY", "UNIT", "SYNTAX", "NO_TARGET", "OP", "UNSUPPORTED", "NO_REFERENCE"):
                counts["literals"] += 1
            if code in ("TIME_GRID", "BUDGET", "EPISODE_ENDED"):
                counts["clock"] += 1
            if code == "BATCH":
                counts["alone"] += 1
            if "reach_mm(" in raw or "offset_mm(" in raw:
                counts["names"] += 1
            if "\n" in raw.strip() and (code or t.get("receipt", {}).get("status") == "failed"):
                counts["short"] += 1
    pool = sorted(k for k, count in counts.items() if count >= 2 and k not in tried)
    return (max(pool, key=counts.get) if pool else None), dict(sorted(counts.items()))


def compare(old_rows, new_rows):
    require([(r["seed"], r["instruction"], r["turns"][0]["rgb"], r["turns"][0]["tree"]["scene"])
             for r in old_rows] == [(r["seed"], r["instruction"], r["turns"][0]["rgb"],
                                     r["turns"][0]["tree"]["scene"]) for r in new_rows], "Unpaired development")
    a, b = statistics(old_rows), statistics(new_rows)
    gains = sorted(set(b["wins"])-set(a["wins"]))
    losses = sorted(set(a["wins"])-set(b["wins"]))
    drops = sorted(set(b["drops"])-set(a["drops"]))
    # A new pass may need physical steps and additional observations that the failed run never made.
    cap = 175 if gains else 110
    cost = all(b[k]*100 <= cap*a[k] for k in ("input_tokens", "output_tokens"))
    saving = (b["output_tokens"]*100 <= a["output_tokens"]*95 and
              b["calls"]-b["valid"] <= a["calls"]-a["valid"])
    accept = not losses and not drops and cost and bool(gains or saving)
    return dict(accept=accept, gains=gains, losses=losses, new_drops=drops, cost_pass=cost, stats=b)


def learn(rows, propose):
    def check(data, edits):
        require([(r["task"], r["seed"]) for r in data] == DEVELOP, "Use the development split only")
        require(all(r["system"] == fingerprint(fetch_trials.role("contact", edits)) and
                    r["operator"] == checkpoint() for r in data), "Unexpected operator or prompt")

    edits, tried, log = [], [], []
    check(rows, edits)
    initial = statistics(rows)
    for i in range(1, LIMIT+1):
        name, evidence = nominate(rows, tried)
        if name is None:
            break
        tried.append(name)
        proposal = edits+[name]
        data = propose(i, proposal)
        check(data, proposal)
        decision = compare(rows, data)
        log.append(dict(edits=proposal, evidence=evidence, **decision))
        if decision["accept"]:
            rows, edits = data, proposal
    return dict(initial=initial, rounds=log, selected=edits, final=statistics(rows))


def settings(task, method, fit, edits):
    if method in ("plain", "card"):
        require(not edits, "Control may not contain changes")
        return None
    if method == "timed":
        require(not edits, "Timing control may not contain changes")
        return dict(gripper=task == "pick", defaults=fit["profiles"][task]["defaults"])
    if method in ("quote", "sequence", "menu"):
        profile = dict(fit["profiles"][task], quoted_names=True)
        if method != "quote" and task == "pick":
            profile["handling"] = choices.SHORT
        return profile
    return fit["profiles"][task]


def save_record(path, value):
    tmp = path.with_suffix(".writing")
    save(tmp, value)
    tmp.replace(path)


def generate(agent, folder, method, trials, fit, edits=()):
    from .fetch import environment
    folder.mkdir(parents=True, exist_ok=True)
    images = folder/"images"
    images.mkdir(exist_ok=True)
    data = []
    for task in TASKS:
        profile = settings(task, method, fit, edits)
        with environment(task) as env:
            for name, seed in trials:
                if name != task:
                    continue
                path = folder/f"{seed}-{method}.json"
                if not path.exists():
                    save_record(path, fetch_trials.episode(env, agent, seed, task, method, images,
                                                           profile=profile, edits=edits))
                r = read_json(path)
                require((r["task"], r["seed"], r["guide"]) == (task, seed, method) and
                        r["system"] == fingerprint(fetch_trials.role(method, edits)) and
                        r["operator"] == checkpoint(), "Mismatched run")
                data.append(r)
                o = r["outcome"]
                print(task, method, seed, len(r["turns"]), o["used"], int(o["touched"]), int(o["lifted"]),
                      int(o["strict"]), round(1000*o["final_m"]), flush=True)
    require([(r["task"], r["seed"]) for r in data] == list(trials), "Missing episodes")
    print(method, statistics(data), flush=True)
    return data


def fit(args):
    calibration = fetch_calibration.choose(list(read(ROOT/"fetch-calibration.jsonl.gz")))
    args.folder.mkdir(parents=True, exist_ok=args.resume)
    with Inference(args.model) as agent:
        generate(agent, args.folder, "card", DEVELOP, calibration)
        base = generate(agent, args.folder, "contact", DEVELOP, calibration)

        def propose(index, edits):
            print("Candidate", index, edits, flush=True)
            return generate(agent, args.folder, f"trial{index}", DEVELOP, calibration, edits)
        ledger = learn(base, propose)
    save_record(args.folder/"ledger.json", ledger)
    print("Selection", ledger, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    os.environ.setdefault("MUJOCO_GL", "egl")
    fit(parser.parse_args())
