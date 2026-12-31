"""Compare one vs two scans per RUA decision with a fixed charge on the simulated clock."""

from collections import Counter
from copy import deepcopy
from itertools import product

from ..contact.evidence import paired
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import paced, panel, study
from .calibration import POSES

TEST = tuple(range(46848, 46864))
SCHEDULE = tuple(zip(paced.DEFAULT, paced.EARLY))
RULE = tuple(zip(paced.METHODS[::2], paced.METHODS[1::2]))
PAIRS = SCHEDULE+RULE+(("early_rescan", "early_rescan_back"), ("gray", "early_rescan"), ("stale", "early_rescan"))


def measures(rows):
    turns = [t for r in rows for t in r["turns"]]
    replies = [t["result"] for t in turns]
    obs = [r["outcome"] for r in rows]
    sets = study.group(rows)
    firsts = [r["turns"][0] for r in rows]
    for a, b in zip(firsts[::2], firsts[1::2]):
        require(study.first(a) == study.first(b), "Later light affected the opening observation")
    pairs = list(zip(firsts[::2], firsts[1::2]))
    changed = sum(a["generation"]["raw"] != b["generation"]["raw"] for a, b in pairs)
    rerouted = [
        a["generation"]["raw"] == b["generation"]["raw"] and
        len(a["result"]["legs"]) == len(b["result"]["legs"]) == 2 and
        a["result"]["legs"][0]["source"] == b["result"]["legs"][0]["source"] and
        a["result"]["legs"][1]["source"] != b["result"]["legs"][1]["source"]
        for a, b in pairs]
    failures = Counter((r.get("error") or {}).get("code", r["status"]) for r in replies if r["status"] != "succeeded")
    return dict(n=len(rows), resets=len(sets), both=sum(s["outcome"]["both"] for s in sets),
                **{k: sum(o[k] for o in obs) for k in ("strict", "timing", "in_window", "complete")},
                late_second=sum(len(o["starts_ms"]) < 2 or o["starts_ms"][1] >= panel.CHANGE for o in obs),
                unstable=sum(not o["stable"] for o in obs), first_drift=changed, rerouted_pairs=sum(rerouted),
                rerouted_passes=sum(d and s["outcome"]["both"] for d, s in zip(rerouted, sets)),
                calls=len(turns), charged_ms=len(turns)*paced.COST, samples=sum(len(t["samples"]) for t in turns),
                errors=dict(failures), **{k: sum(t["generation"][k] for t in turns)
                                         for k in ("input_tokens", "output_tokens")})


def evaluate(entries, robots, arms, seeds, active):
    require([(e["robot"], e["name"]) for e in entries] == list(product(robots, arms)), "Missing timed condition")
    starts, scores = {}, {}
    for e in entries:
        robot, name, rows = e["robot"], e["name"], e["rows"]
        method, vision = arms[name]
        require([(r["seed"], r["branch"]) for r in rows] == list(product(seeds, panel.CHOICES)),
                "Incomplete timed cases")
        for r in rows:
            paced.audit(r, robot, active, method, vision, r["seed"], r["branch"])
            first = r["turns"][0]
            current = deepcopy(study.first(first))
            # One declared onset differs. All other state and the initial image must remain paired.
            next(n for n in current[0]["nodes"] if n["path"] == "left.hand")["actions"]["press"].pop("approach_ms")
            original = starts.setdefault((robot, r["seed"]), current)
            require(original[:2] == current[:2] and (original[-1] == current[-1]) == (vision != "gray"),
                    "Different initial device state, role or frame")
            if vision == "live":
                key = (robot, r["seed"], method.removeprefix("early_"))
                require(current == starts.setdefault(key, current), "Actuator schedule changed the first prompt")
        scores.setdefault(robot, {})[name] = measures(rows)
    return scores


def development(root, folder, stem, methods, dev, test, *, reference="early_rescan", diagnostics=None):
    active, robots = study.settings(root), [study.DEV_ROBOT]
    source, ledger = (root/f"{stem}-{s}" for s in ("development.jsonl.gz", "policy.json"))
    arms = {m: [m, "live"] for m in methods}
    entries = list(read(source)) if folder is None else study.collect(folder, robots, arms, dev)
    scores = evaluate(entries, robots, arms, dev, active)[study.DEV_ROBOT]
    if diagnostics:
        for e in entries:
            scores[e["name"]].update(diagnostics(e["rows"]))
    policy = dict(active=active, scores=scores, records=fingerprint(entries), test=list(test), charge_ms=paced.COST,
                  arms=dict(arms, gray=[reference, "gray"], stale=[reference, "stale"]))
    if folder is not None:
        save_rows(source, entries)
        save(ledger, policy)
    require(read_json(ledger) == policy, "Changed timing condition")
    print("Development", {k: (s["strict"], s["both"], s["rerouted_pairs"]) for k, s in scores.items()})
    return policy, entries


def report(entries, policy):
    scores = evaluate(entries, POSES, policy["arms"], policy["test"], policy["active"])
    effects, schedule, reuse = {}, {}, {}
    for robot, metrics in scores.items():
        groups = {e["name"]: study.group(e["rows"]) for e in entries if e["robot"] == robot}
        records = {e["name"]: e["rows"] for e in entries if e["robot"] == robot}
        changes = []
        for a, b in PAIRS:
            wins = paired(groups, a, b, lambda o: o["both"])
            incidents = paired(groups, a, b, lambda o: o["unstable"])
            old, new = metrics[a], metrics[b]
            rows = list(zip(records[a], records[b]))
            drift = sum(x["turns"][0]["generation"]["raw"] != y["turns"][0]["generation"]["raw"] for x, y in rows)
            loss = sum(x["outcome"]["strict"] and not y["outcome"]["strict"] for x, y in rows)
            valid = not incidents["gained"] and not old["first_drift"] and not new["first_drift"]
            wins.update(new_unstable=incidents["gained"], changed_first=drift, lost_branches=loss)
            if (a, b) in SCHEDULE:
                wins["supported"] = (valid and not drift and new["both"] >= old["both"]+4
                                     and new["strict"] >= old["strict"]+8 and new["timing"] >= old["timing"])
            if (a, b) in RULE:
                wins["supported"] = (valid and not loss and new["rerouted_passes"] >= 8 and
                                     all(4*new[k] <= 3*old[k] for k in ("calls", "output_tokens")))
            changes.append(wins)
        effects[robot] = changes
        schedule[robot] = all(c["supported"] for c in changes[:4])
        reuse[robot] = all(c["supported"] for c in changes[4:8])
    csv = table([dict(robot=r, method=k, **s) for r, arms in scores.items() for k, s in arms.items()])
    return csv, dict(policy=fingerprint(policy), records=fingerprint(entries), changes=effects,
                     schedule=schedule, reuse=reuse)


if __name__ == "__main__":
    study.run("paced", paced.METHODS, panel.DEV, TEST, prepare=development, evaluate=report)
