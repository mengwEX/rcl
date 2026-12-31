"""Test proposed index syntax on the first repair, stopping before any further model decision."""

import argparse
import re
from itertools import product
from pathlib import Path

from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.language import check_source

from ..contact.evidence import ROOT
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from ..sim_pool import physics_pool
from . import echo, numbered, panel, study, trials

# Each proposal changes just the spelling of the selected indices. All existing checks still apply.
MODES = ("original", "spaces", "bare", "both")
INDEX = r"[1-9][0-9]{0,2}"


def spelling(raw, mode):
    require(mode in MODES, "Unknown syntax proposal")
    check_source(raw)
    if mode == "original":
        return raw
    line = raw.strip()
    separator = " *, *" if mode in ("spaces", "both") else ","
    numbers = f"{INDEX}(?:{separator}{INDEX})*"
    match = re.fullmatch(rf"select\(({numbers})\)", line)
    if not match and mode in ("bare", "both"):
        match = re.fullmatch(f"({numbers})", line)
    return "select("+match[1].replace(" ", "")+")" if match else raw


def attempts(root):
    entry, = [e for e in read(root/"remap-development.jsonl.gz") if e["name"] == "retry_select"]
    rows = entry["rows"]
    require([(r["seed"], r["branch"]) for r in rows] == list(product(echo.DEV, echo.CHOICES)),
            "Expected all four continuations and all development starts")
    cfg = study.settings(root)
    records = []
    for row in rows:
        trials.audit(row, study.DEV_ROBOT, cfg, "retry_select", "live", row["seed"], row["branch"])
        turns = row["turns"]
        offers = [i for i, t in enumerate(turns) if "repair_fields" in t.get("form", {})]
        if not offers:
            continue
        require(offers == [2] and turns[2]["tree"]["scene"]["tick"] == 340 and
                turns[0]["receipt"]["status"] == "succeeded", "Unexpected repair prefix")
        answer = turns[2]
        raw = answer["generation"]["raw"]
        choices = {}
        for mode in MODES:
            text = spelling(raw, mode)
            source, denial, _ = numbered.bind(answer["tree"], row["method"], text, answer["light_sample"], turns[:2])
            choices[mode] = dict(spelling=text, source=source, error=denial and denial["error"]["code"])
        sources = {c["source"] for c in choices.values()}-{None}
        require(choices["original"]["source"] == answer["bound"] and len(sources) <= 1 and
                (not answer["bound"] or all(x["source"] == answer["bound"] for x in choices.values())),
                "A relaxation changed a valid binding or produced conflicting actions")
        records.append((row, choices, next(iter(sources), None)))
    return cfg, records


def simulate(job):
    from rcl.sim.backend import door_environment

    config, cases = job
    out = []
    robot = study.DEV_ROBOT
    with door_environment(robot) as env:
        for row, choices, source in cases:
            record = dict(seed=row["seed"], branch=row["branch"], choices=choices)
            out.append(record)
            if not source:
                continue
            device = trials.setup(env, robot, config, row["seed"], row["method"])
            host = Adapter(device)
            start = host.observe()
            a, _, current = row["turns"][:3]
            initial = host.run("first", start["snapshot"], a["bound"], syntax=COMPACT)
            now = host.observe()
            require(initial["status"] == "succeeded" and dict(now, snapshot=current["tree"]["snapshot"]) ==
                    current["tree"], "Unexpected state before reinterpreting the reply")
            check = host.check(now["snapshot"], source, syntax=COMPACT, preview=True)
            require(check["status"] == "valid", "Recovered call failed host validation")
            result = host.run("proposal", now["snapshot"], source, syntax=COMPACT)
            require(not host.last_fault and result["before"] == now["snapshot"] and
                    result["after"] == host.observe()["snapshot"], "Lost switch feedback")
            result = dict(result, before="before", after="after")
            record.update(receipt=result, check=check, trace=device.trace())
    return out


def report(cases, logs):
    from rcl.session import Session

    require(len(cases) == len(logs), "Missing grammar cases")
    stats = {k: dict(mode=k, offers=len(cases), bound=0, new=0, new_correct=0, new_wrong=0, new_faults=0)
             for k in MODES}
    for (row, options, source), record in zip(cases, logs):
        identity = dict(seed=row["seed"], branch=row["branch"], choices=options)
        if not source:
            require(record == identity, "Unexpected motion on rejection")
            continue
        require({k: record[k] for k in identity} == identity, "Different binding or start")
        tree = row["turns"][2]["tree"]
        sim = Session()
        sim._bind(tree)
        check = sim.check(tree["snapshot"], source, syntax=COMPACT, preview=True)
        trace, receipt = record["trace"], record["receipt"]
        require(record["check"] == check and receipt["request_id"] == "proposal" and
                receipt["elapsed_ms"] == (trace["ticks"]-340)*20, "Changed request or receipt")
        for key in ("hand_contact", "lever_rad"):
            require(row["trace"][key][:341] == trace[key][:341], "Different prefix before rejection")
        trials.measured(dict(tree=tree, check=check, receipt=receipt), trace, list(trials.sensor(trace)))


        grade = panel.grade(trace, numbered.goals(row["seed"], row["branch"]))
        motion = (receipt["status"] == "succeeded" and grade["stable"] and grade["released"]
                  and grade["in_window"] and len(grade["touched"]) == 4 and all(grade["touched"]))
        for k, rule in options.items():
            if rule["source"]:
                stats[k]["bound"] += 1
                if not options["original"]["source"]:
                    stats[k]["new"] += 1
                    stats[k]["new_faults"] += not motion
                    stats[k]["new_correct"] += motion and grade["timing"]
                    stats[k]["new_wrong"] += motion and not grade["timing"]
    candidates = [k for k, v in stats.items() if v["new_correct"] >= 4 and not v["new_faults"] and not v["new_wrong"]]
    return table(list(stats.values())), dict(traces=fingerprint(logs), inputs=fingerprint(cases), candidates=candidates)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("collect", "audit", "replay"))
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--workers", type=int, default=2)
    args = p.parse_args()
    config, cases = attempts(args.root)
    archive, ledger, sheet = [args.root/f"spacing.{s}" for s in ("jsonl.gz", "json", "csv")]
    if args.mode != "audit":
        work = [(config, cases[i:i+8]) for i in range(0, len(cases), 8)]
        with physics_pool(args.workers) as pool:
            fresh = [item for batch in pool.imap(simulate, work) for item in batch]
    if args.mode == "collect":
        csv, decision = report(cases, fresh)
        save_rows(archive, fresh)
        save(ledger, decision)
        with sheet.open("x", encoding="utf-8") as stream:
            stream.write(csv)
    data = list(read(archive))
    if args.mode != "audit":
        require(fresh == data, "Physics drift")
    csv, decision = report(cases, data)
    require(csv == sheet.read_text() and decision == read_json(ledger), "Changed grammar results")
    print(csv)


if __name__ == "__main__":
    main()
