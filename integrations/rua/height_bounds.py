"""Check an optional height error bound at both ends of each measured interval."""

import argparse
import json
from collections import Counter
from decimal import Decimal
from itertools import product
from pathlib import Path

from benchmarks.walking import read, require
from rcl import RCLError
from rcl.move_reference import HeightPlan

from . import move_groups as groups

ERRORS = (0, .25, 1)


def possible(step, path, threshold, error):
    """Classify both extremes independently. No changes to the recorded receipt."""
    a, b = [Decimal(str(groups.moves.point(step[key], path)[2])) for key in ("before", "after")]
    tags = set()
    for sign in (-1, 1):
        delta = 1000*(b-a)+sign*Decimal(str(error))
        tags.add("rose" if delta >= threshold else "fell" if delta <= -threshold else None)
    return tags


def assess(first, menu, rule, threshold, error):
    plan = HeightPlan.read(first["source"]+"\n"+rule, first["before"], menu=menu,
                           openings=[first["source"]], request_id="first",
                           threshold_mm=threshold, delta_error_mm=error)
    readings = {path: possible(first, path, threshold, error) for path in menu.paths}
    uncertain = any(len(options) > 1 for options in readings.values())
    try:
        outcome = plan.resolve(first["receipt"], first["after"])
    except RCLError as exc:
        if exc.detail["code"] != "UNOBSERVED" or not uncertain:
            raise
        return "unknown"
    tag = rule.split("(", 1)[1].split(")", 1)[0]
    targets = tuple(p for p in menu.paths if tag in readings[p])
    require(not uncertain and outcome.targets == targets and outcome.tag == tag,
            "Incorrect dispatch subset for the possible height changes")
    return "match" if targets else "skip"


def audit(robot, path, *, control=False):
    cases = {}
    for seed, row in zip(groups.TEST, read(path), strict=True):
        case = groups.scenario(robot, seed)
        groups.inspect(row, case, control)
        first = row["first"]
        menu = groups.menu_for(first["before"], case)
        for threshold, error in product((12, case["mm"], case["mm"]+1), ERRORS):
            result = cases.setdefault((threshold, error), Counter())
            for tag in groups.probe.TAGS:
                rule = groups.program(case, tag, "forward")
                result[assess(first, menu, rule, threshold, error)] += 1
    return [dict(robot=robot, threshold=t, delta_error_mm=e, **{k: c[k] for k in ("match", "skip", "unknown")})
            for (t, e), c in cases.items()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("robot", choices=groups.moves.ROBOTS)
    parser.add_argument("--control", type=Path, help="Use a separate scripted confirmation file")
    args = parser.parse_args()
    path = args.control or groups.ROOT / f"{args.robot}-test.jsonl.gz"
    print(json.dumps(audit(args.robot, path, control=bool(args.control))))


if __name__ == "__main__":
    main()
