"""Compare raw switch IDs, observed color tags, and selecting by the displayed tag."""

import argparse
import json
from contextlib import closing, nullcontext
from itertools import product
from pathlib import Path

from benchmarks.walking import equal, read, require, save
from rcl import RCLError
from rcl.conformance import check_tree

from ..contact.inference import Inference, checkpoint, rgb_digest
from . import registration
from . import requests as q
from .spec import KEYS

DEV = range(64600, 64604)
TEST = range(64616, 64640)
MODES = ("ids", "observed", "tagged")
ROLE = q.ROLE + """
If present, observed maps switch IDs to color tags from the camera.
Use exactly the form offered. A tag starts with @ and refers to one switch."""
TAGS = tuple("@"+name for name in q.COLORS)


def scenario(seed):
    require(type(seed) is int and (seed in DEV or seed in TEST), "Unknown registered switch arrangement")
    dev = seed in DEV
    i = seed-(DEV if dev else TEST).start
    prior = q.scenario((q.DEV if dev else q.TEST).start+i)
    palette = dict(zip(q.COLORS, ("blue", "red", "yellow", "green"), strict=True))
    return {**prior, "seed": seed, "colors": [palette[v] for v in prior["colors"]],
            "rails": [-16+(11*i+3) % 33, -16+(5*i+18) % 33]}


def schedule(seed, modes=MODES):
    for i, (language, intent, reverse) in enumerate(product(q.LANGUAGES, q.INTENTS, (False, True))):
        start = (seed+i) % len(modes)
        for mode in modes[start:]+modes[:start]:
            yield language, intent, reverse, mode


def display(tree, menu, tags, request, reverse, mode):
    """No task generator, target IDs, expected order or palette enter the sensor path."""
    data = {"request": request, "left_to_right": list(KEYS)}
    if mode in ("observed", "tagged"):
        data["observed"] = {k: "@"+tags[k] for k in KEYS}
    offered = menu.tagged(tree, TAGS) if mode == "tagged" else menu
    data["available"] = [label for label, _ in offered.choices][::-1 if reverse else 1]
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")), offered


def registered(tree, record):
    labels = registration.labels(record)
    require(len(labels) == 4 and set(labels.values()) == set(q.COLORS), "Incomplete or ambiguous registration")
    for key in KEYS:
        require(tree["scene"]["objects"][key].get("tags") == [labels[key]], "Incorrect registered tag")
    return labels


def bind(offer, raw, tree):
    try:
        return offer.bind(raw, tree)
    except RCLError as exc:
        if exc.detail["code"] != "NO_CHOICE":
            raise
        return None


def capture(station, case):
    """Register the same head image used for inference and preflight every choice."""
    host = q.reset(station, case)
    png, reading = station.rgb(), station.registration
    tree = host.observe()
    labels = registered(tree, reading)
    require(reading["rgb"] == rgb_digest(png), "Registration and operator images differ")
    menu = q.choices(tree, case["seed"])
    menu.preflight(host)
    return host, png, reading, tree, labels, menu


def execute(station, host, case, tree, operator, reading, role, answers):
    """Run each distinct accepted choice once from the shared opening."""
    require(host.observe() == tree, "Changed device during selection")
    before = q.opening(host)
    branches = {code: q.branch(station, case, code, before)
                for code in dict.fromkeys(d["code"] for d in answers if d["code"])}
    return dict(case=case, role=role, operator=checkpoint() if operator is not None else None,
                rgb_sha256=reading["rgb"], reading=reading, before=before, answers=answers, branches=branches)


def episode(station, operator, seed):
    case = scenario(seed)
    host, png, reading, tree, labels, menu = capture(station, case)
    answers = []
    for lang, intent, reverse, mode in schedule(seed):
        user, offer = display(tree, menu, labels, q.task(case, lang, intent), reverse, mode)
        if operator is None:
            program = q.sequence(case["keys"], case["hold"], intent)
            reply = {"raw": next(label for label, code in offer.choices if code == program)}
        else:
            reply = operator(ROLE, user, png)
        source = bind(offer, reply["raw"], host.observe())
        answers.append(dict(language=lang, intent=intent, reverse=reverse, mode=mode,
                            user=user, reply=reply, code=source))
    return execute(station, host, case, tree, operator, reading, ROLE, answers)


def evidence(row, case, role, control):
    tree = row["before"]
    check_tree(tree)
    require(equal(case, row["case"]) and tree["snapshot"] == "t0-r0" and tree["scene"]["tick"] == 0
            and row["role"] == role and row["operator"] == (None if control else checkpoint())
            and row["rgb_sha256"] == row["reading"]["rgb"], "Changed calibration or episode")
    labels = registered(tree, row["reading"])
    menu = q.choices(tree, case["seed"])
    branches = row["branches"]
    require(list(branches) == list(dict.fromkeys(d["code"] for d in row["answers"] if d["code"] is not None)),
            "Different execution branches")
    samples = {}
    for code, branch in branches.items():
        require(equal(branch["run"]["before"], tree), "Changed branch placement")
        registered(branch["run"]["after"], row["reading"])
        samples[code] = q.inspect_branch(case, code, branch)
    return tree, labels, menu, samples


def inspect(row, seed, *, control=False):
    case = scenario(seed)
    tree, labels, menu, samples = evidence(row, case, ROLE, control)
    scores = {}
    for key, answer in zip(schedule(seed), row["answers"], strict=True):
        lang, intent, reverse, mode = key
        user, offer = display(tree, menu, labels, q.task(case, lang, intent), reverse, mode)
        reply, code = answer["reply"], answer["code"]
        require(equal([answer[k] for k in ("language", "intent", "reverse", "mode")], list(key))
                and answer["user"] == user and isinstance(reply["raw"], str)
                and bind(offer, reply["raw"], tree) == code, "Changed prompt or binding")
        scores[key] = q.classify(case, intent, samples.get(code))
        if control or scores[key] == "correct":
            require(code == q.sequence(case["keys"], case["hold"], intent), "Wrong switch sequence")
        if control:
            require(set(reply) == {"raw"} and scores[key] == "correct", "Scripted calibration failed")
        else:
            q.check_generation(reply)
    return scores, samples


def audit(path, seeds, *, control=False, station=None):
    rows, records = [], []
    hits = 0
    for seed, row in zip(seeds, read(path), strict=True):
        records.append(inspect(row, seed, control=control))
        if station is not None:
            q.replay(station, row)
            require(station.registration == row["reading"], "Pixel votes changed")
        labels = registration.labels(row["reading"])
        hits += sum(labels[k] == color for k, color in zip(KEYS, row["case"]["colors"], strict=True))
        rows.append(dict(case=row["case"], branches=list(row["branches"]),
                         rgb_sha256=row["rgb_sha256"], answers=row["answers"]))
    result = q.summarize(rows, records, control=control, modes=("ids", "tagged"))
    result["tags_correct"] = hits
    result["tags_total"] = len(rows)*len(KEYS)
    result["vs_ids"] = result.pop("comparison")
    for first, second, key in (("observed", "tagged", "vs_observed"), ("ids", "observed", "registration")):
        other = q.summarize(rows, records, control=control, modes=(first, second))
        result["observed"] = other["observed"]
        result[key] = other["comparison"]
    result["prefer_tags"] = result["vs_ids"]["eligible"] and result["vs_observed"]["eligible"]
    return result


def command(description, name, dev, test, run_episode, examine, score):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("action", choices=["run", "audit", "replay"])
    parser.add_argument("--development", action="store_true")
    parser.add_argument("--control", action="store_true")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.control and not args.out:
        parser.error("Write scripted controls to a separate path")
    seeds = dev if args.development else test
    path = args.out or q.ROOT / (name + ("-dev.jsonl.gz" if args.development else "-test.jsonl.gz"))
    if args.action == "audit":
        result = score(path, seeds, control=args.control)
    else:
        from .device import Station

        with closing(Station(register=True)) as station:
            if args.action == "run":
                with nullcontext() if args.control else Inference(args.model) as operator:
                    def trials():
                        for seed in seeds:
                            row = run_episode(station, operator, seed)
                            marks, _ = examine(row, seed, control=args.control)
                            print(seed, sum(v == "correct" for v in marks.values()), len(row["branches"]), flush=True)
                            yield row
                    save(path, trials())
            result = score(path, seeds, station=station if args.action == "replay" else None, control=args.control)
    print(json.dumps(result, allow_nan=False, indent=2))


def main():
    command(__doc__, "names", DEV, TEST, episode, inspect, audit)


if __name__ == "__main__":
    main()
