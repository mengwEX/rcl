"""A separate wording check on 32 physical resets after the first verified release."""

from collections import Counter

from .. import inventory
from ..contact import review
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save
from . import shared, tasks, update_study, updates
from .completion import completion

TEST = tuple(range(51200, 51232))
ARMS = updates.FOLLOWUP+updates.REPHRASED
WORDINGS = ("", "contrast_")


def trigger(root):
    """Count actual stop violations in development. No comparison results or generated repairs."""
    rows = review.collect(read(root/"updates-development.jsonl.gz"))
    policy = read_json(root/"updates-policy.json")
    require(review.digest(rows) == policy["records"], "Changed source development records")
    refusals, moved, seen = 0, 0, 0
    requests = set()
    for guide in ("resume", "resume_back"):
        for row in rows[guide]:
            requests.add(row["instruction"])
            if row["task"] != "stop":
                continue
            reply = update_study.decision(row)
            if reply:
                seen += 1
                refusals += reply["result"]["status"] == "rejected"
                moved += update_study.moved_after_stop(row)
    require(moved > 0, "Missing original failure")
    return dict(original=policy["records"], seen=seen, rejected=refusals, moved=moved), requests


def design(seeds, previous):
    """Pair every instruction change with the same opening in the original language."""
    texts, counts = {}, Counter()
    for seed in seeds:
        spec = tasks.layout("shared", seed)
        counts[spec["color"], spec["palette"]["a"], spec["palette"]["p"], spec["zh"],
               spec["initial"]["a"][0] > 1.3] += 1
        original = [updates.instruction(t, spec) for t in updates.TASKS]
        edited = [updates.instruction(t, spec, updates.REPHRASED[0]) for t in updates.TASKS]
        require(set(original) <= previous and previous.isdisjoint(edited), "Wrong language comparison")
        both = original+edited
        require(len(set(both)) == 6 and len({s.split("\n")[0] for s in both}) == 1,
                "Mismatched initial message or duplicate update")
        texts[seed] = both
    require(len(counts) == 32 and set(counts.values()) == {1}, "Unbalanced physical or language factors")
    return fingerprint(texts)


def prepare(root, folder, stem, methods, dev, test):
    require((stem, methods, dev, test) == ("followup", (), (), TEST), "Wrong follow-up protocol")
    source, familiar = trigger(root)
    require(all(set(test).isdisjoint(inventory.reserved(s, root.parent)) and
                set(test).isdisjoint(inventory.discovered(s, root.parent)) for s in inventory.plan()),
            "Reused study seed")
    policy = dict(test=list(test), arms=dict(zip(ARMS, ARMS)), development=source,
                  instructions=design(test, familiar), additional_clean=4, input_allowance=64)
    path = root/"followup-policy.json"
    if folder is not None:
        save(path, policy)
    require(policy == read_json(path), "Changed phrasing, conditions or protocol")
    return policy, {}


def same_prefix(chunk):
    """Check the opening through the actual delivery of the new instruction, if reached."""
    inputs, outputs, paths, views = set(), set(), set(), set()
    for row in chunk:
        first = row["turns"][0]
        inputs.add((first["role_sha256"], first["user_sha256"], first["rgb"],
                    fingerprint(dict(first["tree"], snapshot=None))))
        outputs.add(tuple(t["generation"]["raw"] for t in row["turns"] if t["tree"]["scene"]["tick"] == 0))
        turn = update_study.decision(row)
        if turn:
            paths.add(fingerprint(row["trace"]["ticks"][:57]))
            views.add((turn["role_sha256"], turn["rgb"], fingerprint(dict(turn["tree"], snapshot=None))))
    require(len(inputs) == 1, "The operator could distinguish the follow-up before release")
    return (len(outputs) == len(paths) == len(views) == 1 and
            all(row["outcome"]["first"] and update_study.decision(row) is not None for row in chunk))


def arms_for(candidate):
    return tuple(prefix+name+suffix for prefix in WORDINGS for name in ("resume", candidate)
                 for suffix in ("", "_back"))


def summarize(groups, policy, *, candidate="counted"):
    expected = arms_for(candidate)
    require(tuple(groups) == expected, "Changed conditions or order")
    scores, clean = {}, {}
    evidence = {}
    for arms in (expected[:4], expected[4:]):
        subset = {k: groups[k] for k in arms}
        block, detail = update_study.evaluate(subset, dict(zip(arms, arms)), policy["test"])
        for k, rows in subset.items():
            scores[k] = block[k]
            scores[k]["stops_seen"] = sum(row["task"] == "stop" and update_study.decision(row) is not None
                                         for row in rows)
            clean[k] = {r["seed"] for r in detail[k] if r["outcome"]["all_clean"]}
            evidence[k] = dict(clean=sorted(clean[k]),
                               after_stop=[r["seed"] for r in detail[k] if r["outcome"]["after_stop"]])
    changed = [seed for i, seed in enumerate(policy["test"])
               if not same_prefix([row for k in expected for row in groups[k][3*i:3*i+3]])]
    return scores, clean, evidence, changed


def screen(groups, scores, clean, policy, changed, *, candidate="counted"):
    """A stricter result must survive both phrasings and both menu orders."""
    formats = ("resume", candidate)
    sets = {prefix+name: clean[prefix+name] & clean[prefix+name+"_back"]
            for prefix in WORDINGS for name in formats}
    full = {name: sets[name] & sets["contrast_"+name] for name in formats}
    gained, lost = full[candidate]-full["resume"], full["resume"]-full[candidate]
    hazards, declines, expensive = [], [], []

    def incident(row, issue):
        return row["outcome"]["dropped"] if issue == "dropped" else completion(row)["multi_load"]

    for prefix in WORDINGS:
        for suffix in ("", "_back"):
            a, b = (prefix+method+suffix for method in formats)
            for x, y in zip(groups[a], groups[b]):
                for issue in ("dropped", "multi_load"):
                    if incident(y, issue) and not incident(x, issue):
                        hazards.append([b, y["task"], y["seed"], issue])
            declines.extend([b, task] for task in updates.TASKS if scores[b][task] < scores[a][task])
            if scores[b]["input_tokens"] > scores[a]["input_tokens"]+policy["input_allowance"]*len(groups[a]):
                expensive.append(b)
    after_stop = sum(scores[prefix+candidate+suffix]["after_stop"]
                     for prefix in WORDINGS for suffix in ("", "_back"))
    supported = (not changed and not hazards and not declines and not expensive and not after_stop
                 and not lost and len(gained) >= policy["additional_clean"])
    return dict(both_orders={k: sorted(v) for k, v in sets.items()}, all_twelve={k: sorted(v) for k, v in full.items()},
                gained=sorted(gained), lost=sorted(lost), new_incidents=hazards, declines=declines,
                over_budget=expensive, **{candidate+"_after_stop": after_stop}, unmatched=changed, supported=supported)


def report(groups, policy, pairs, *, candidate="counted"):
    scores, clean, evidence, changed = summarize(groups, policy, candidate=candidate)
    gate = screen(groups, scores, clean, policy, changed, candidate=candidate)
    rows = []
    for method, values in scores.items():
        fields = {k: values[k] for k in ("n", "same_prefix", "strict", "clean_wait", "all_clean", "stops_seen",
                                         "after_stop", *updates.TASKS, "drops", "multi_load", "calls",
                                         "input_tokens", "output_tokens")}
        rows.append(dict(method=method, **fields))
    return table(rows), dict(policy=fingerprint(policy), records=review.digest(groups), cases=evidence, gate=gate)


if __name__ == "__main__":
    shared.run("followup", (), (), TEST, (), tasks=updates.TASKS, prepare=prepare, evaluate=report)
