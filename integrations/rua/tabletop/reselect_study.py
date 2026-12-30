"""RUA chooses a new program after rejection. Report recoveries separately from clean passes."""

from .. import reconsider
from ..contact import review
from ..contact.evidence import paired
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import shared, study
from .completion import completion

BASE = "semantic"
TEST = tuple(range(46656, 46720))
PAIRS = ((BASE, "chosen"), (BASE, "flipped"), ("chosen", "flipped"), ("gray", "chosen"))


def evaluate(groups, arms, seeds):
    shared.verify(groups, arms, seeds)
    scores = {name: shared.metrics(rows) for name, rows in groups.items()}
    sets = {}
    for name, rows in groups.items():
        control = groups[BASE] if name != "gray" else rows
        scores[name].update(reconsider.effects(control, rows, table=True))
        sets[name] = list(shared.summaries(rows))
        for s, group in zip(sets[name], shared.triple(rows)):
            s["outcome"]["all_wait"] = all(completion(r)["strict_wait"] for r in group)
        scores[name]["all_wait"] = sum(s["outcome"]["all_wait"] for s in sets[name])
    return scores, sets


def development(root, folder, stem, methods, dev, test):
    # Reuse only the fixed development control. Generate every confirmation arm from scratch.
    source, ledger = (root/f"{stem}-{s}" for s in ("development.jsonl.gz", "policy.json"))
    arms = {m: m for m in methods}
    new = (review.collect(read(source)) if folder is None else
           study.load(folder, arms, shared.product_list(dev)))
    baseline = review.collect(read(root/"prefixes-development.jsonl.gz"))[BASE]
    groups = {BASE: baseline, **new}
    scores, _ = evaluate(groups, {BASE: BASE, **arms}, dev)
    best, improved = reconsider.choose(scores, BASE, table=True)
    policy = dict(scores=scores, records=review.digest(groups), test=list(test), selected=best,
                  improved=improved, arms={BASE: BASE, "chosen": best, "flipped": best+"_back", "gray": best})
    if folder is not None:
        save_rows(source, review.packed(new))
        save(ledger, policy)
    require(policy == read_json(ledger), "Changed development results")
    print("Development", {k: (s["strict"], s["repair_passed"], s["all_wait"]) for k, s in scores.items()}, best)
    return policy, new


def report(groups, policy, pairs):
    scores, sets = evaluate(groups, policy["arms"], policy["test"])
    effects = []
    for a, b in pairs:
        change = paired(sets, a, b, lambda o: o["all_wait"])
        hazards = paired(sets, a, b, lambda o: o["hazard"])
        old, new = scores[a], scores[b]
        change.update(new_hazards=hazards["gained"], clean=paired(sets, a, b, lambda o: o["all_clean"]),
                      supported=(len(change["gained"]) >= len(change["lost"])+6 and not hazards["gained"]
                                 and new["all_clean"] >= old["all_clean"]
                                 and all(new[k] >= old[k] for k in shared.TASKS)
                                 and new["strict_wait"] >= old["strict_wait"] and not new["drift"]))
        effects.append(change)
    return (table([dict(method=k, **s) for k, s in scores.items()]),
            dict(policy=fingerprint(policy), records=review.digest(groups), changes=effects,
                 both_orders=all(c["supported"] for c in effects[:2]),
                 recommend=policy["improved"] and all(c["supported"] for c in effects[:2])))


if __name__ == "__main__":
    shared.run("reselect", reconsider.METHODS, test=TEST, pairs=PAIRS, prepare=development, evaluate=report)
