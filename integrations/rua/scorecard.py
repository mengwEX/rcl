"""Compare fixed RUA interfaces over complete physical resets. Exclude development and replay jobs."""

import argparse
import csv
import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from . import records as sets
from .contact.calibration import strict as push_pass
from .contact.evidence import paired
from .navigation.calibration import strict as maze_pass
from .report import HERE, require, table
from .rsi import read_json
from .switch.paced_study import PAIRS as PACED_PAIRS
from .switch.signature_study import PAIRS as SIGNATURE_PAIRS
from .tabletop.completion import completion

# Descriptive contrasts fixed before these studies are combined. The original study gates take precedence.
CONTRASTS = {
    "push": (("typed", "nominal"), ("nominal", "calibrated")),
    "hands": (("single", "parked"), ("parked", "axis")),
    "layout": (("parked", "lines"), ("lines", "paths"), ("paths", "paths_reverse")),
    "maze": (("hand", "travel"),),
    "route": (("step", "route"),),
    "hold": (("exact", "hold"),),
    "finish": (("terminal", "refresh"), ("gray", "refresh")),
    "junction": (("raw", "visit"),),
    "selectors": (("visit", "scoped"), ("tokens", "scoped"), ("scoped", "steer"), ("gray", "scoped")),
    "cue": (("current", "journal"), ("journal", "remember"), ("masked", "journal")),
    "delayed": (("journal", "tagged"), ("lit", "tagged"), ("blind_tag", "tagged")),
    "approach": (("heading", "arrival"),),
    "pressure": (("plain", "lines"),),
    "panels": (("fields", "series"), ("series", "sensed_series"), ("sensed", "sensed_series")),
    "timers": (("header", "literal"), ("literal", "remaining"), ("stale", "remaining"), ("gray", "remaining")),
    "paced": PACED_PAIRS,
    "signatures": SIGNATURE_PAIRS,
    "echo": (("forget", "channels"),),
    "recall": (("channels", "copy_channels"), ("copy_current", "copy_channels"),
               ("copy_timeline", "copy_channels"), ("copy_channels", "reverse_channels")),
    "numbered": (("listed", "signature"), ("signature", "slots_memory"), ("listed", "slots_memory"),
                 ("slots_current", "slots_memory")),
    "lookup": (("slots_memory", "slot_map"),),
    "rows": (("slot_map", "map_rows"), ("slot_map", "map_rows_back"), ("map_rows", "map_rows_back"),
             ("slots_memory", "map_rows"), ("hide_past", "map_rows"), ("hide_present", "map_rows")),
    "frames": (("map_rows", "per_frame"), ("map_rows_back", "per_frame_back"),
               ("map_rows", "map_rows_back"), ("per_frame", "per_frame_back"),
               ("hide_past", "per_frame"), ("hide_present", "per_frame")),
    "remap": (("slot_map", "chosen"), ("slot_map", "flipped"), ("chosen", "flipped"),
              ("hide_past", "chosen"), ("hide_present", "chosen")),
    "fetch": (("timed", "contact"),),
    "interaction": (("quote", "menu"),),
    "refined": (),  # Per-task choices were recorded before confirmation.
    "table": (("base", "menu"),),
    "workbench": (("menu", "shortlist"),),
    "transfer": (("separate", "plan"),),
    "script": (("separate", "moves"),),
    "references": (("linked", "attributes"), ("attributes", "aliases")),
    "drafts": (("reread", "project"),),
    "access": (("stages", "column"), ("column", "preflight")),
    "selection": (("literal", "indexed"), ("indexed", "reverse")),
    "lessons": (("checked", "examples"), ("examples", "routine")),
    "filtering": (("examples", "filtered"), ("routine", "filtered_routine")),
    "shared": (("examples", "per_move"),),
    "patterns": (("titles", "named"), ("named", "reordered")),
    "bindings": (("forms", "described"), ("described", "backwards")),
    "spelling": (("reordered", "semantic"), ("sources", "consistent"), ("consistent", "semantic"),
                 ("all_tags", "semantic"), ("semantic", "opposite")),
    "prefixes": (("semantic", "renamed"), ("opposite", "renamed_back"), ("semantic", "short"),
                 ("opposite", "short_back"), ("short", "revised"), ("short_back", "revised_back"),
                 ("renamed", "revised"), ("renamed_back", "revised_back"), ("semantic", "revised"),
                 ("opposite", "revised_back"), ("semantic", "opposite"), ("renamed", "renamed_back"),
                 ("short", "short_back"), ("revised", "revised_back")),
    "updates": (("tail", "resume"), ("tail_back", "resume_back"), ("tail", "tail_back"),
                ("resume", "resume_back"), ("gray", "resume"), ("silent", "resume")),
    "reselect": (("semantic", "chosen"), ("semantic", "flipped"), ("chosen", "flipped"), ("gray", "chosen")),
}


@dataclass(frozen=True)
class Episode:
    instruction: str
    eligible: bool
    strict: bool
    primary: bool
    incident: bool
    calls: int
    input_tokens: int
    output_tokens: int
    rejected: int


def assess(study, row):
    o = row["outcome"]
    eligible = True
    if study in sets.PUSH:
        strict = push_pass(o)
        incident, eligible = o["dropped"], not o["started_in_goal"]
    elif study in sets.MAZE+sets.SIGNS:
        strict = maze_pass(o) if study in sets.MAZE else row["score"]["strict"]
        incident = o["wall_ticks"] or o["terminated"]
    elif study in sets.LEVER:
        strict, incident = o["strict"], not o["stable"]
    elif study in sets.FETCH:
        strict, incident, eligible = o["strict"], o["dropped"], o["initial_m"] >= .05
    elif study in sets.TABLETOP:
        detail = completion(row)
        strict, incident = o["strict"], o["dropped"] or detail["multi_load"]
        if study == "updates":
            from .tabletop.update_study import moved_after_stop
            incident = incident or moved_after_stop(row)
    else:
        raise ValueError(study)
    primary = detail["clean_wait"] if study in sets.TABLETOP else strict
    turns = row["turns"]
    actions = [t["result"] if "result" in t else t.get("receipt", t.get("check")) for t in turns]
    counts = [sum(t["generation"][k] for t in turns) for k in ("input_tokens", "output_tokens")]
    require(not primary or strict, "A clean success must also pass the task")
    return Episode(row["instruction"], bool(eligible), bool(strict), bool(primary), bool(incident), len(turns),
                   *counts, sum(v["status"] == "rejected" for v in actions))


def collect(study, root=HERE):
    groups = {}
    for method, name, lang, key, r in sets.cases(study, root):
        context = "all" if study in sets.SHARED else name
        sub = name if study in sets.SHARED else str(key).split("/")[-1]
        group = groups.setdefault((context, lang), {}).setdefault(method, {})
        identity = (r["seed"], sub)
        require(identity not in group, "Duplicate observation")
        group[identity] = assess(study, r)
    require(groups, "Empty study")
    return groups


def resets(data, expected):
    chunks = defaultdict(list)
    for (seed, _), r in data.items():
        chunks[seed].append(r)
    result = []
    for seed, group in sorted(chunks.items()):
        require(len(group) == expected and len({r.eligible for r in group}) == 1, "Missing or mixed reset")
        if group[0].eligible:
            result.append(dict(seed=seed, outcome=dict(primary=all(r.primary for r in group),
                               strict=all(r.strict for r in group), incident=any(r.incident for r in group))))
    return result


def compare(study, context, lang, arms, before, after):
    a, b = arms[before], arms[after]
    require(a.keys() == b.keys() and all(a[k].instruction == b[k].instruction and
            a[k].eligible == b[k].eligible for k in a), "Unpaired instruction or eligibility")
    n = sets.repetitions(study)
    groups = {k: resets(arms[k], n) for k in (before, after)}
    pairs = paired(groups, before, after, lambda o: o["primary"])
    strict = paired(groups, before, after, lambda o: o["strict"])
    events = paired(groups, before, after, lambda o: o["incident"])
    new_cases = [list(k) for k in sorted(a) if a[k].eligible and not a[k].incident and b[k].incident]
    closed_cases = [list(k) for k in sorted(a) if a[k].eligible and a[k].incident and not b[k].incident]
    require(groups[before], "No eligible reset")
    stats = dict(study=study, context=context, language=lang, baseline=before, candidate=after,
                 unit="all_clean" if study in sets.TABLETOP else "all_strict",
                 alternatives=n, resets=len(groups[before]), excluded=len(a)//n-len(groups[before]),
                 gained=len(pairs["gained"]), lost=len(pairs["lost"]), sign_test=pairs["sign_test"],
                 new_affected_resets=len(events["gained"]), cleared_resets=len(events["lost"]),
                 new_incidents=len(new_cases), removed_incidents=len(closed_cases))
    for letter, method in (("a", before), ("b", after)):
        rows = [r for r in arms[method].values() if r.eligible]
        stats[letter+"_complete"] = sum(r["outcome"]["primary"] for r in groups[method])
        for field in ("strict", "incident", "calls", "input_tokens", "output_tokens", "rejected"):
            stats[letter+"_"+field] = sum(getattr(r, field) for r in rows)
    require(stats["b_complete"]-stats["a_complete"] == stats["gained"]-stats["lost"],
            "Unbalanced paired effects")
    require(stats["b_incident"]-stats["a_incident"] == len(new_cases)-len(closed_cases),
            "Unbalanced incident counts")
    return stats, dict(primary=pairs, all_strict=strict, incidents=events,
                       new_cases=new_cases, closed_cases=closed_cases)


def select(study, name, root):
    options = list(CONTRASTS[study])
    if study in ("refined", "recall", "numbered", "lookup", "spelling", "prefixes"):
        policy = read_json(sets.directory(study, root)/f"{study}-policy.json")
        if study == "refined":
            return [("menu", policy[name]["chosen"])]
        masked = ("hide_past", "hide_present") if study in sets.MEMORY else ("gray",)
        options.extend((k, policy["selected"]) for k in masked)
    return options


def build(studies=sets.STUDIES, root=HERE):
    lines, rows = [], []
    for study in studies:
        arms = collect(study, root)
        for (name, lang), group in arms.items():
            for a, b in select(study, name, root):
                require(a in group and b in group, f"Missing {study} arm for {name} {lang} ({a}, {b})")
                line, evidence = compare(study, name, lang, group, a, b)
                lines.append(line)
                rows.append(dict(study=study, context=name, language=lang, **evidence))
    text = table(lines)
    ledger = dict(csv_sha256=hashlib.sha256(text.encode()).hexdigest(), comparisons=rows)
    require(len(list(csv.DictReader(text.splitlines()))) == len(rows), "Scorecard shape changed")
    return text, json.dumps(ledger, indent=2, ensure_ascii=False, allow_nan=False)+"\n"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--studies", nargs="+", choices=sets.STUDIES, default=sets.STUDIES)
    p.add_argument("--root", type=Path, default=HERE)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = p.parse_args()
    require(len(set(args.studies)) == len(args.studies), "Duplicate comparison")
    if (args.write or args.check) and tuple(args.studies) != sets.STUDIES:
        p.error("The saved scorecard covers every comparison")
    lines, ledger = build(args.studies, args.root)
    for suffix, content in (("csv", lines), ("json", ledger)):
        path = args.root/("scorecard."+suffix)
        if args.write:
            with path.open("x", encoding="utf-8") as stream:
                stream.write(content)
        if args.check:
            require(path.read_text(encoding="utf-8") == content, "Scorecard drift")
    print(lines)


if __name__ == "__main__":
    main()
