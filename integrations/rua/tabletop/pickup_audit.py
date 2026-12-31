"""Apply the same three pickup declarations to each recorded continuation. No new decisions."""

import argparse
from collections import Counter
from itertools import product

from rcl import resume, transfer

from ..contact import review
from ..contact.fetch_limits import preflight
from ..plan import Replay, execute
from ..report import read, require, table
from ..rsi import read_json
from . import delivery, trials, updates
from .calibration import ROOT


def classify(row):
    """Replay only the first answer to the update. No task label enters the dispatch check."""
    opening, turn = row["turns"][:2]
    tree = turn["tree"]
    require(tree["scene"]["tick"] == 57 and len(opening["result"]["legs"]) == 2,
            "Expected an observed release and retreat")
    slots = trials.LIMIT-2
    calls, context = updates.window(tree, slots, row["guide"], [opening])
    first = transfer.prepare(context["result"]["bound"], context["start"], max_pairs=1).pairs[0][0]
    other, = (key for key, p in tree["scene"]["objects"].items() if p["role"] == "object" and key != first)
    reply, original = turn["generation"]["raw"].strip(), turn["result"]
    require((reply in calls) == (original["status"] == "succeeded") and
            (reply in calls or original["status"] == "rejected" and not original["legs"]), "Changed answer")
    accepted = []
    for label, ids in (("none", []), ("other", [other]), ("both", [other, first])):
        declaration = "tool.expect_pickups("+",".join(ids)+")"
        replay = Replay(tree, original, None, preflight)
        result = execute(resume.dispatch(reply, tree, slots, "rua-1", pickups=declaration, **context), replay)
        if result["status"] == "rejected":
            require(replay.index == -1 and not result["legs"] and result["error"]["code"] == "NO_CHOICE",
                    "A refusal reached the transport")
        else:
            require(result.pop("pickups") == ids and dict(result, offered=list(calls)) == original and
                    replay.index+1 == len(original["legs"]), "Declared pickups changed an accepted plan")
            actual = [leg["source"] for leg in original["legs"] if ".pick(" in leg["source"]]
            require(actual == [f"tool.pick({load})" for load in ids], "Unmatched pickup leg")
            accepted.append(label)
    require(len(accepted) == int(reply in calls), "Expected one or zero matches on this fixture")
    return accepted[0] if accepted else "outside"


def summarize(root):
    groups = review.collect(read(root/"delivery.jsonl.gz"))
    require(tuple(groups) == delivery.ARMS and review.digest(groups) == read_json(root/"delivery.json")["records"],
            "Unexpected delivery evidence")
    report = []
    for method, rows in groups.items():
        counts = Counter()
        for row, (seed, task) in zip(rows, product(delivery.TEST, updates.TASKS), strict=True):
            require((row["seed"], row["task"], row["guide"]) == (seed, task, method), "Wrong continuation")
            counts[task, classify(row)] += 1
        for task in updates.TASKS:
            report.append(dict(method=method, task=task, n=len(delivery.TEST),
                               **{k: counts[task, k] for k in ("none", "other", "both", "outside")}))
    return table(report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = summarize(ROOT)
    path = ROOT/"pickup-orders.csv"
    if args.write:
        with path.open("x") as output:
            output.write(text)
    if args.check:
        require(text == path.read_text(), "Changed pickup order summary")
    print(text, end="")
