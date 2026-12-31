"""Check explicit transfers after a count-only reminder failed. Keep the previous release test intact."""

from .. import inventory
from ..contact import review
from ..report import read, require
from ..rsi import fingerprint, read_json, save
from . import equivalent, followup, shared, update_study, updates

TEST = tuple(range(53056, 53088))
ARMS = followup.arms_for("effects")


def trigger(root):
    """The completed count comparison supplies the failure, wording set and budget for the next study."""
    source = read_json(root/"followup-policy.json")
    ledger = read_json(root/"followup.json")
    groups = review.collect(read(root/"followup.jsonl.gz"))
    require(tuple(groups) == followup.ARMS and review.digest(groups) == ledger["records"] and
            fingerprint(source) == ledger["policy"], "Unverified count comparison")
    moved = {name: sum(update_study.moved_after_stop(row) for k in groups if name in k for row in groups[k])
             for name in ("resume", "counted")}
    require(moved["counted"] == ledger["gate"]["counted_after_stop"] > moved["resume"] and
            not ledger["gate"]["supported"], "Missing failure of the count reminder")
    texts = {row["instruction"] for row in groups["resume"]}
    return dict(records=ledger["records"], after_stop=moved), texts, source


def prepare(root, folder, stem, methods, dev, test):
    require((stem, methods, dev, test) == ("effects", (), (), TEST), "Different planned transfer study")
    require(set(test).isdisjoint(followup.TEST+equivalent.TEST) and
            all(set(test).isdisjoint(inventory.reserved(s, root.parent)) and
                set(test).isdisjoint(inventory.discovered(s, root.parent)) for s in inventory.plan()),
            "Reused reset numbers")
    failure, originals, prior = trigger(root)
    policy = dict(test=list(TEST), arms=dict(zip(ARMS, ARMS)), discovery=failure,
                  instructions=followup.design(test, originals), additional_clean=prior["additional_clean"],
                  input_allowance=prior["input_allowance"])
    path = root/"effects-policy.json"
    if folder is not None:
        save(path, policy)
    require(policy == read_json(path), "Changed prompts, criteria or discovery evidence")
    return policy, {}


def report(groups, policy, pairs):
    return followup.report(groups, policy, pairs, candidate="effects")


if __name__ == "__main__":
    shared.run("effects", (), (), TEST, (), tasks=updates.TASKS, prepare=prepare, evaluate=report)
