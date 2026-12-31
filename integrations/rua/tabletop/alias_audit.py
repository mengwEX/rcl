"""Measure the physical effects of alias-only first replies on existing offers. No agent credit."""

import argparse
import hashlib
import json
from pathlib import Path

from rcl import macro
from rcl.adapter import Adapter
from rcl.language import RCLError

from ..contact.fetch_limits import preflight
from ..contact.inference import rgb_digest
from ..plan import Replay, execute
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import (
    evidence,
    patterns,
    prefix_study,
    registration,
    shared,
    spelling,
    spelling_study,
    tasks,
    transfers,
)
from .calibration import ROOT
from .completion import loads
from .trials import LIMIT

GUIDES = {"spelling": ("all_tags", "semantic", "opposite"), "prefixes": ("semantic", "opposite")}
TESTS = {"spelling": spelling_study.TEST, "prefixes": prefix_study.TEST}


def match(row):
    """Keep the menu exactly as sent. Do not supply a different set of permitted calls."""
    t = row["turns"][0]
    tree, raw = t["tree"], t["generation"]["raw"]
    method = row["guide"]
    role, user = transfers.prompt(tree, row["instruction"], [], LIMIT, method)
    require(t["role_sha256"] == fingerprint(role) and hashlib.sha256(user.encode()).hexdigest() == t["user_sha256"],
            "Different offer")
    calls = json.loads(user)["available_calls"]
    result = t["result"]
    require(result["status"] == "rejected" and result["error"]["code"] == "NO_CHOICE"
            and not result["legs"] and raw.strip() not in calls,
            "Expected a first refusal without dispatch")
    lib = patterns.library("named")
    offer = macro.alias_menu(tree, calls, slots=LIMIT, library=lib)
    try:
        _, listed = offer.bind(raw, tree, slots=LIMIT, library=lib)
    except RCLError:
        return None
    require(macro.bind(raw, tree, library=lib, tags=True) == macro.bind(listed, tree, library=lib, tags=True),
            "Different expansion")
    # Keep the whole prompt. Only grant extra spellings to rows retained by the existing
    # task-independent relation filter, which never reads the request or score.
    preferred = spelling.offers(tree, LIMIT, "semantic")
    subset = [line for line in calls if line in preferred]
    narrowed = macro.alias_menu(tree, calls, slots=LIMIT, library=lib, aliases_for=subset)
    for i, line in enumerate(calls, 1):
        require(narrowed.bind(line, tree, slots=LIMIT, library=lib) == (i, line), "Changed exact row")
    try:
        _, checked = narrowed.bind(raw, tree, slots=LIMIT, library=lib)
    except RCLError as exc:
        require(exc.detail["code"] == "NO_CHOICE" and listed not in subset, "Unexpected alias refusal")
        return listed, False
    require(checked == listed and listed in subset, "Changed meaning under subset")
    return listed, True


def select(root, study, comparison):
    stem = study if comparison else study+"-development"
    ledger = study if comparison else study+"-policy"
    seeds = TESTS[study] if comparison else shared.DEVELOP
    hashes, keys, chosen, stats = {}, {}, [], {}
    for guide in GUIDES[study]:
        keys[guide] = []
        stats[guide] = dict(study=study, menu=guide, trials=len(seeds)*3, first_refused=0, no_choice=0,
                            matched=0, dispatched=0, physical_pass=0, moves_without_pass=0, drops=0, multi_load=0,
                            kept=0, kept_pass=0, blocked_pass=0, blocked_miss=0)
    for entry in read(root/f"{stem}.jsonl.gz"):
        row, method = entry["row"], entry["method"]
        hashes.setdefault(method, []).append(fingerprint(row))
        if method not in keys:
            continue
        keys[method].append((row["task"], row["seed"]))
        require(row["guide"] == method and row["color"], "Unexpected control")
        if row["turns"][0]["result"]["status"] != "rejected":
            continue
        stats[method]["first_refused"] += 1
        if row["turns"][0]["result"]["error"]["code"] != "NO_CHOICE":
            continue
        stats[method]["no_choice"] += 1
        result = match(row)
        if result is not None:
            chosen.append((row, *result))
    require(all(k == shared.product_list(seeds) for k in keys.values()) and
            fingerprint(list(hashes.items())) == read_json(root/f"{ledger}.json")["records"], "Changed source trials")
    return stats, chosen


def measure(world, view, row, listed, saved=None):
    from .world import Driver, Recorder
    log = Recorder(world, "shared", row["seed"])
    observed = registration.observe(view, True)
    require(observed == row["registration"] and rgb_digest(view(color=True)) == row["turns"][0]["rgb"],
            "Changed opening camera or labels")
    driver = Driver(log.start, log.step, registration=observed, **transfers.profile(row["guide"]))
    host = Adapter(driver)
    tree = host.observe()
    if saved is not None:
        require(dict(tree, snapshot=saved["tree"]["snapshot"]) == saved["tree"], "Unpaired replay reset")
        tree = saved["tree"]
        respond = Replay(tree, saved["result"], host, preflight)
    else:
        def respond(name, args):
            return getattr(host, name)(**args)
    result = execute(transfers.flow(listed, tree, LIMIT, row["guide"], 0), respond)
    require(host.last_fault is None, "Driver fault")
    end = host.observe()
    if saved is not None:
        end = dict(end, snapshot=saved["end"]["snapshot"])
    # No invented continuation. Only the recorder holds the device for the rest of the horizon.
    trace = log.finish(driver)
    return dict(source=fingerprint(row), tree=tree, listed=listed, result=result, end=end, trace=trace)


def inspect(stats, row, listed, kept, sample):
    first = row["turns"][0]
    tree, result, trace = (sample[k] for k in ("tree", "result", "trace"))
    require(sample["source"] == fingerprint(row) and sample["listed"] == listed and
            dict(tree, snapshot=first["tree"]["snapshot"]) == first["tree"], "Unpaired opening or call")
    replay = Replay(tree, result, None, preflight)
    require(execute(transfers.flow(listed, tree, LIMIT, row["guide"], 0), replay) == result
            and replay.tree == sample["end"], "Changed first plan")
    task = row["task"]
    spec = tasks.layout("shared", row["seed"])
    outcome = tasks.score(task, spec, trace)
    states = [dict(tree=tree)]+[dict(tree=t["after"]) for t in result["legs"] if "after" in t]
    evidence.check_trace(dict(row, turns=states, end=sample["end"], trace=trace, outcome=outcome), spec)
    passed = outcome["strict"]
    moved = bool(trace["used"])
    stats["matched"] += 1
    stats["dispatched"] += moved
    stats["physical_pass"] += passed
    stats["moves_without_pass"] += moved and not passed
    stats["drops"] += outcome["dropped"]
    stats["multi_load"] += bool(loads(trace)[1])
    stats["kept"] += kept
    stats["kept_pass"] += kept and passed
    stats["blocked_pass"] += not kept and passed
    stats["blocked_miss"] += not kept and moved and not passed
    return dict(study=stats["study"], menu=row["guide"], seed=row["seed"], task=task,
                raw=first["generation"]["raw"], listed=listed, used_ticks=trace["used"],
                physical_pass=int(passed), kept=kept)


def build(root, comparison, *, simulator=None, saved=None):
    require(simulator is not None or saved is not None, "Supply a live simulator or saved archive")
    totals, cases, evidence = [], [], []
    for study in (GUIDES if comparison else ["spelling"]):
        groups, pairs = select(root, study, comparison)
        for row, listed, kept in pairs:
            previous = None if saved is None else next(saved, None)
            require(saved is None or previous is not None, "Missing alias test")
            sample = measure(*simulator, row, listed, previous) if simulator else previous
            require(previous is None or previous == sample, "Physical replay drift")
            cases.append(inspect(groups[row["guide"]], row, listed, kept, sample))
            evidence.append(sample)
        totals.extend(groups.values())
    require(saved is None or next(saved, None) is None, "Extra alias test")
    return table(totals), cases, evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("collect", "audit", "replay"))
    parser.add_argument("--comparison", action="store_true")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    name = "alias-comparison" if args.comparison else "alias-development"
    archive, ledger, sheet = (args.root/f"{name}.{ext}" for ext in ("jsonl.gz", "json", "csv"))
    saved = None if args.mode == "collect" else read(archive)
    if args.mode == "audit":
        csv, cases, samples = build(args.root, args.comparison, saved=saved)
    else:
        from .camera import camera
        from .world import World
        world = World()
        with camera(world) as view:
            csv, cases, samples = build(args.root, args.comparison, simulator=(world, view), saved=saved)
        if args.mode == "collect":
            save_rows(archive, samples)
            save(ledger, dict(records=fingerprint(samples), cases=cases))
            with sheet.open("x", encoding="utf-8") as stream:
                stream.write(csv)
    require(dict(records=fingerprint(samples), cases=cases) == read_json(ledger)
            and sheet.read_text() == csv, "Alias test drift")
    print(csv)


if __name__ == "__main__":
    main()
