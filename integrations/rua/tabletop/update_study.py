"""Paired interruptions. The operator sees the next instruction only after the first delivery."""

from itertools import product

from ..contact import review
from ..contact.evidence import paired
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import shared, study, transfers, updates
from . import transfer_study as common
from .updates import TASKS

DEV = tuple(range(46080, 46112))
TEST = tuple(range(46208, 46272))
PAIRS = (("tail", "resume"), ("tail_back", "resume_back"), ("tail", "tail_back"),
         ("resume", "resume_back"), ("gray", "resume"), ("silent", "resume"))


def decision(row):
    """The first opportunity to respond to the update, even if RUA rejects it or chooses badly."""
    return next((t for t in row["turns"] if t["tree"]["scene"]["tick"] == 57), None)


def moved_after_stop(row):
    return row["task"] == "stop" and any(
        "receipt" in leg and not leg["source"].startswith("wait_ms(")
        for turn in row["turns"] if turn["tree"]["scene"]["tick"] >= 57 for leg in turn["result"]["legs"])


def comparable(chunk):
    initial = [r["turns"][0] for r in chunk]
    for key in ("rgb", "role_sha256", "user_sha256"):
        require(len({t[key] for t in initial}) == 1, "Follow-up leaked into opening")
    require(len({fingerprint(dict(t["tree"], snapshot=None)) for t in initial}) == 1,
            "Inconsistent initial observation")
    opening = [[(t["generation"]["raw"], t["user_sha256"], t["role_sha256"], t["rgb"]) for t in r["turns"]
                if t["tree"]["scene"]["tick"] == 0] for r in chunk]
    decisions = [decision(r) for r in chunk]
    if not all(decisions) or any(sequence != opening[0] for sequence in opening):
        return False
    require(len({fingerprint(r["trace"]["ticks"][:57]) for r in chunk}) == 1 and
            len({fingerprint(dict(t["tree"], snapshot=None)) for t in decisions}) == 1,
            "Different motion or state before user update")
    for key in ("rgb", "role_sha256"):
        require(len({t[key] for t in decisions}) == 1, "Follow-up changed camera or role")
    expected = 1 if chunk[0]["guide"] == "silent" else len(TASKS)
    require(len({t["user_sha256"] for t in decisions}) == expected, "Wrong update visibility")
    return True


def evaluate(groups, arms, seeds):
    require(list(groups) == list(arms), "Missing guides")
    scores, data = {}, {}
    openings = {}
    for name, rows in groups.items():
        method = arms[name]
        require([(r["seed"], r["task"]) for r in rows] == list(product(seeds, TASKS)), "Wrong split")
        for row in rows:
            transfers.audit(row, row["task"], row["seed"], method, name != "gray", shared=True)
            start = row["turns"][0]
            if name != "gray":
                identity = start["user_sha256"], start["role_sha256"], start["rgb"]
                require(identity == openings.setdefault(row["seed"], identity), "Guide changed the opening")
        stats = common.monitored(rows)
        groups_of_three = list(shared.summaries(rows))
        ready = changed = 0
        for chunk, summary in zip(shared.triple(rows), groups_of_three):
            require(len({r["instruction"] for r in chunk}) == 3, "Missing follow-up")
            if comparable(chunk):
                ready += 1
                changed += len({decision(r)["generation"]["raw"] for r in chunk}) == 3
            summary["outcome"]["after_stop"] = moved_after_stop(chunk[0])
        data[name] = groups_of_three
        stats.update(resets=len(groups_of_three), same_prefix=ready, three_replies=changed,
                     updates_seen=sum(decision(r) is not None and method != "silent" for r in rows))
        for k in ("all_three", "all_clean", "hazard", "after_stop"):
            stats[k] = sum(g["outcome"][k] for g in groups_of_three)
        stats.update({task: sum(r["outcome"]["strict"] for r in rows if r["task"] == task) for task in TASKS})
        scores[name] = stats
    common.verify_views(groups)
    return scores, data


def development(root, folder, stem, methods, dev, test):
    archive, ledger = (root/f"{stem}-{ext}" for ext in ("development.jsonl.gz", "policy.json"))
    arms = {m: m for m in methods}
    groups = (review.collect(read(archive)) if folder is None else
              study.load(folder, arms, shared.product_list(dev, TASKS)))
    scores, _ = evaluate(groups, arms, dev)
    policy = dict(scores=scores, records=review.digest(groups), test=list(test), selected="resume",
                  arms=dict(arms, gray="resume", silent="silent"))
    if folder is not None:
        save_rows(archive, review.packed(groups))
        save(ledger, policy)
    require(policy == read_json(ledger), "Changed update split, evidence or guides")
    print("Development", {k: (s["strict"], s["all_clean"], s["after_stop"]) for k, s in scores.items()})
    return policy, groups


def report(groups, policy, pairs):
    scores, data = evaluate(groups, policy["arms"], policy["test"])
    changes = []
    for a, b in pairs:
        effect = paired(data, a, b, lambda o: o["all_clean"])
        hazards = paired(data, a, b, lambda o: o["hazard"])
        post = paired(data, a, b, lambda o: o["after_stop"])
        effect.update(new_hazards=hazards["gained"], after_stop=post,
                      supported=(len(effect["gained"]) >= len(effect["lost"])+6 and not hazards["gained"]
                                 and not scores[b]["after_stop"] and all(scores[b][k] >= scores[a][k] for k in TASKS)))
        changes.append(effect)
    return (table([dict(method=k, **v) for k, v in scores.items()]),
            dict(policy=fingerprint(policy), records=review.digest(groups), changes=changes,
                 both_orders=all(c["supported"] for c in changes[:2])))


if __name__ == "__main__":
    shared.run("updates", updates.METHODS, DEV, TEST, PAIRS, tasks=TASKS, prepare=development, evaluate=report)
