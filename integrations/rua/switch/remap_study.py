"""Conditional field selection on the same sensor readings after a rejected program."""

from .. import reconsider
from ..report import read, require
from ..rsi import fingerprint, read_json, save, save_rows
from . import echo, echo_study, study

BASE = "slot_map"
TEST = tuple(range(46464, 46480))
PAIRS = ((BASE, "chosen"), (BASE, "flipped"), ("chosen", "flipped"))


def measure(entries, scores):
    base = {e["robot"]: e["rows"] for e in entries if e["name"] == BASE}
    for e in entries:
        robot, name, rows = e["robot"], e["name"], e["rows"]
        control = rows if name in ("hide_past", "hide_present") else base[robot]
        scores[robot][name].update(reconsider.effects(control, rows, table=False))


def development(root, folder, stem, methods, dev, test):
    active, robots = study.settings(root), [study.DEV_ROBOT]
    source, ledger = (root/f"{stem}-{s}" for s in ("development.jsonl.gz", "policy.json"))
    arms = {m: [m, "live"] for m in methods}
    new = list(read(source)) if folder is None else study.collect(folder, robots, arms, dev, echo.CHOICES)
    entries = [*read(root/"lookup-development.jsonl.gz"), *new]
    scores = echo_study.examine(entries, robots, {BASE: [BASE, "live"], **arms}, dev, active)
    measure(entries, scores)
    scores = scores[robots[0]]
    best, improved = reconsider.choose(scores, BASE, table=False)
    policy = dict(active=active, scores=scores, records=fingerprint(entries), test=list(test), selected="chosen",
                  improved=improved, arms={BASE: [BASE, "live"], "chosen": [best, "live"],
                  "flipped": [best+"_back", "live"], "hide_past": [best, "hide_past"],
                  "hide_present": [best, "hide_present"]})
    if folder is not None:
        save_rows(source, new)
        save(ledger, policy)
    require(read_json(ledger) == policy, "Changed repair results")
    print("Development", {k: (s["strict"], s["repair_passed"], s["complete_sets"]) for k, s in scores.items()}, best)
    return policy, new


def report(entries, policy):
    sheet, data = echo_study.report(entries, policy, contrasts=PAIRS, augment=measure)
    complete = {robot: all(c["supported"] for c in changes[:2]) for robot, changes in data["changes"].items()}
    data.update(both_orders=complete, recommend=policy["improved"] and all(complete.values()))
    return sheet, data


if __name__ == "__main__":
    study.run("remap", reconsider.METHODS, echo.DEV, TEST, choices=echo.CHOICES,
              prepare=development, evaluate=report)
