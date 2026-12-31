"""Retrospective contract check. Supply reference placements only to the auditor. No new agent credit."""

import argparse
from collections import Counter

from rcl import expect, projection

from ..contact.fetch_limits import preflight
from ..plan import Replay, execute
from ..report import read, require, table
from ..rsi import fingerprint, read_json
from . import shared, tasks
from .calibration import ROOT
from .completion import completion
from .trials import LIMIT


def inspect(row, counts, *, study="shared", pickup=False):
    """Keep the original order and measurement requirements. No synthesized or replacement moves."""
    counts["trials"] += 1
    first = row["turns"][0]
    tree, result = first["tree"], first["result"]
    if result["status"] == "rejected":
        require(not result["legs"], "Unexpected partial script")
        counts["prior_refusals"] += 1
        return
    require(len(row["turns"]) == 1 and result["status"] == "succeeded"
            and result["legs"][-1]["after"] == row["end"], "Expected one completed proposal")
    route = tasks.route(row["task"], tasks.layout("shared" if study == "shared" else row["task"], row["seed"]))
    final = dict(route)
    goal = "tool.expect("+",".join(v for pair in final.items() for v in pair)+")"
    if pickup:
        goal += f"\ntool.expect_first({route[0][0]})"
    passed = completion(row)["clean_wait"]
    counts["accepted"] += 1
    counts["clean"] += int(passed)
    if row["task"] == "swap":
        actual = [leg["source"] for leg in result["legs"]]
        for i, (load, dest) in enumerate(route):
            expected = [f"tool.pick({load})", f"tool.place({dest})"]
            if actual[i*2:i*2+2] != expected:
                field = "early_wait" if i == 2 and actual[4:5] and actual[4].startswith("wait_ms(") else f"miss_{i+1}"
                counts[field] += 1
                break
    replay = Replay(tree, result, None, preflight)
    checked = execute(expect.dispatch(goal, result["bound"], tree, LIMIT, "rua-0"), replay)
    if checked["status"] == "rejected":
        code = checked["error"]["code"]
        require(replay.index == -1 and (code == "PROJECTED_GOAL" or pickup and code == "FIRST_PICK")
                and not checked["legs"],
                "Different refusal")
        if code == "FIRST_PICK":
            require(not row["outcome"]["first"] and row["outcome"]["lifts"][:1] == [checked["error"]["actual"]],
                    "Declared and observed pickup differ")
            counts["wrong_first"] += 1
        counts["would_block"] += 1
        counts["blocked_clean"] += int(passed)
        return
    require(checked["legs"] == result["legs"] and replay.tree == row["end"], "Changed original calls")
    if checked["status"] == "failed":
        require(checked["error"]["code"] in ("STALE", "GOAL"), "Different motion failure")
        counts["final_mismatch"] += 1
    else:
        require(checked["status"] == "succeeded" and checked["measured"]["snapshot"] == row["end"]["snapshot"],
                "Missing final check")
        counts["measured"] += 1
        counts["measured_clean"] += int(passed)


def report(root=ROOT):
    names = (*shared.METHODS, "gray")
    hashes = {name: [] for name in names}
    ids = {name: [] for name in names}
    rows = {(name, task): dict(method=name, task=task, trials=0, prior_refusals=0, accepted=0, clean=0,
                               would_block=0, blocked_clean=0, final_mismatch=0, measured=0, measured_clean=0,
                               miss_1=0, miss_2=0, miss_3=0, early_wait=0)
            for name in names for task in tasks.TASKS}
    for entry in read(root/"shared.jsonl.gz"):
        name, row = entry["method"], entry["row"]
        hashes[name].append(fingerprint(row))
        ids[name].append((row["task"], row["seed"]))
        inspect(row, rows[name, row["task"]])
    require(all(items == shared.product_list(shared.CONFIRM) for items in ids.values())
            and fingerprint(list(hashes.items())) == read_json(root/"shared.json")["records"],
            "Different source archive")
    return table(list(rows.values()))


def _groups(root, visit, fields):
    summary = []
    for study in ("shared", "lessons", "filtering"):
        groups, hashes = {}, {}
        for entry in read(root/(study+".jsonl.gz")):
            name, row = entry["method"], entry["row"]
            hashes.setdefault(name, []).append(fingerprint(row))
            counts = groups.setdefault((name, row["task"]), Counter())
            visit(row, counts, study=study)
        require(fingerprint(list(hashes.items())) == read_json(root/(study+".json"))["records"],
                "Changed placement source archive")
        for (method, task), counts in groups.items():
            require(counts["trials"] == 64 and counts["accepted"]+counts["prior_refusals"] == 64,
                    "Missing trial")
            summary.append(dict(study=study, method=method, task=task, **{k: counts[k] for k in fields}))
    return summary


def pickups(root=ROOT):
    """Measure the additional order refusal only after a successful final placement projection."""
    def visit(row, counts, *, study):
        inspect(row, counts, study=study, pickup=True)

    fields = ("trials", "prior_refusals", "accepted", "clean", "would_block", "wrong_first", "blocked_clean",
              "final_mismatch", "measured", "measured_clean")
    rows = _groups(root, visit, fields)
    for counts in rows:
        require(counts["accepted"] == counts["would_block"]+counts["final_mismatch"]+counts["measured"],
                "Missing pickup trial")
    return table(rows)


def _releases(row, counts, *, study):
    counts["trials"] += 1
    first = row["turns"][0]
    tree, result = first["tree"], first["result"]
    if result["status"] == "rejected":
        require(not result["legs"], "Unexpected partial script")
        counts["prior_refusals"] += 1
        return
    require(len(row["turns"]) == 1 and result["status"] == "succeeded" and result["legs"][-1]["after"] == row["end"],
            "Expected a completed script")
    view = projection.final_releases(result["bound"], tree, slots=LIMIT)
    # Independently reconstruct each final pair from the actual ordered receipts.
    actions = [leg["source"] for leg in result["legs"] if not leg["source"].startswith("wait_ms(")]
    moves = []
    for pick, place in zip(actions[::2], actions[1::2], strict=True):
        require(pick.startswith("tool.pick(") and place.startswith("tool.place(")
                and pick.endswith(")") and place.endswith(")"), "Unexpected action")
        moves.append((pick.removeprefix("tool.pick(")[:-1], place.removeprefix("tool.place(")[:-1]))
    final = {load: (i, target) for i, (load, target) in enumerate(moves)}
    loads = {k for k, p in tree["scene"]["objects"].items() if p["role"] == "object"}
    seen = [(s["pair"], s["load"], s["to"]) for s in view["releases"]]
    require(view["snapshot"] == tree["snapshot"] and view["transfers"] == len(moves)
            and view["first_pick"] == (moves[0][0] if moves else None)
            and view["no_transfer_for"] == sorted(loads-final.keys())
            and seen == sorted((i, k, dest) for k, (i, dest) in final.items()), "Changed release sequence")
    spec = tasks.layout("shared" if study == "shared" else row["task"], row["seed"])
    route = tasks.route(row["task"], spec)
    right = {s["load"]: s["to"] for s in view["releases"]} == dict(route)
    wrong_first = view["first_pick"] != route[0][0]
    passed = bool(completion(row)["clean_wait"])
    counts["accepted"] += 1
    counts["clean"] += int(passed)
    counts["fewer_loads"] += int(bool(view["no_transfer_for"]))
    counts["repeated_load"] += int(len(moves) > len(final))
    counts["matching_targets"] += int(right)
    counts["matching_wrong_first"] += int(right and wrong_first)
    counts["matching_wrong_first_failed"] += int(right and wrong_first and not passed)
    counts["matching_failed"] += int(right and not passed)
    counts["other_clean"] += int(not right and passed)


def releases(root=ROOT):
    """Compare read-only last releases with the corresponding dispatch records and the independent grade."""
    fields = ("trials", "prior_refusals", "accepted", "clean", "fewer_loads", "repeated_load",
              "matching_targets", "matching_wrong_first", "matching_wrong_first_failed", "matching_failed", "other_clean")
    return table(_groups(root, _releases, fields))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    report_type = parser.add_mutually_exclusive_group()
    parser.set_defaults(report=(report, "expectations"))
    report_type.add_argument("--pickups", dest="report", action="store_const", const=(pickups, "pickups"))
    report_type.add_argument("--releases", dest="report", action="store_const", const=(releases, "releases"))
    args = parser.parse_args()
    generate, name = args.report
    csv, path = generate(), ROOT/(name+".csv")
    if args.check:
        require(path.read_text() == csv, "Changed placement audit")
    elif args.write:
        path.write_text(csv)
    else:
        print(csv, end="")


if __name__ == "__main__":
    main()
