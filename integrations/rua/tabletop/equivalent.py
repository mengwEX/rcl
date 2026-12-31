"""Does accepting an alternate name for exactly the same program help on new physical starts?"""

import csv
from collections import Counter

from rcl import macro

from .. import inventory
from ..contact import review
from ..report import require, table
from ..rsi import fingerprint, read_json, save
from . import followup, patterns, retarget, shared, spelling, tasks
from .completion import completion

TEST = tuple(range(52000, 52064))
PAIRS = (("semantic", "same_ids"), ("opposite", "same_ids_back"))
ARMS = tuple(k for pair in PAIRS for k in pair)


def trigger(root):
    """Use the two spelling-only recoveries from the completed correction study for discovery."""
    groups, _, _ = retarget.comparison(root, read_json(root/"reselect-policy.json"))
    _, cases = retarget.inspect(groups)
    prior = [(r["method"], int(r["seed"]), r["task"]) for r in csv.DictReader(cases.splitlines())
             if r["decision"] == "unchanged" and r["strict"] == "1"]
    require(prior, "No observed alternate spelling")
    return dict(records=review.digest(groups), examples=[list(v) for v in prior])


def prepare(root, folder, stem, methods, dev, test):
    require((stem, methods, dev, test) == ("equivalent", (), (), TEST), "Different program comparison")
    require(not set(test).intersection(followup.TEST) and
            all(set(test).isdisjoint(inventory.reserved(s, root.parent)) and
                set(test).isdisjoint(inventory.discovered(s, root.parent)) for s in inventory.plan()),
            "Reused reset number")
    counts = Counter()
    for seed in test:
        spec = tasks.layout("shared", seed)
        counts[spec["color"], spec["palette"]["a"], spec["palette"]["p"], spec["zh"],
               spec["initial"]["a"][0] > 1.3] += 1
    require(len(counts) == 32 and set(counts.values()) == {2}, "Unbalanced starts")
    require(tuple(spelling.BY_ID.items()) == tuple((b, a) for a, b in PAIRS), "Changed menus")
    policy = dict(test=list(TEST), arms=dict(zip(ARMS, ARMS)), discovery=trigger(root), minimum_new=2)
    path = root/"equivalent-policy.json"
    if folder is not None:
        save(path, policy)
    require(policy == read_json(path), "Different policy or development trigger")
    return policy, {}


def matches(row):
    """A match may change text, never the tool, pattern, objects, destinations or order."""
    library = patterns.library("named")
    entries = []
    for i, turn in enumerate(row["turns"]):
        result = turn["result"]
        if "matched_call" not in result:
            continue
        raw, listed = turn["generation"]["raw"].strip(), result["matched_call"]
        a, b = (macro.CALL.fullmatch(s) for s in (raw, listed))
        require(a and b and raw != listed and a[1] == b[1] and a[2].split(",")[0] == b[2].split(",")[0],
                "Changed application")
        require(all(macro.bind(s, turn["tree"], library=library, tags=True) == result["bound"]
                    for s in (raw, listed)), "Changed resolved transfers")
        entries.append(dict(turn=i, raw=raw, listed=listed, bound=result["bound"]))
    return entries


def prefix(row, until):
    return [(t["rgb"], t["role_sha256"], t["user_sha256"], t["generation"]["raw"],
             fingerprint(dict(t["tree"], snapshot=None))) for t in row["turns"][:until]]


def compare(control, candidate):
    """Require identical operator inputs and answers through the first spelling difference."""
    actions, drift, failures, hazards, lost = [], [], [], [], []
    require(len(control) == len(candidate), "Mismatched condition lengths")
    for a, b in zip(control, candidate):
        key = [b["seed"], b["task"]]
        require(key == [a["seed"], a["task"]] and a["instruction"] == b["instruction"],
                "Unpaired alternate names")
        edits = matches(b)
        until = edits[0]["turn"]+1 if edits else None
        different = prefix(a, until) != prefix(b, until)
        if different:
            drift.append(key)
        if edits:
            if not different:
                old = a["turns"][until-1]["result"]
                require(old["status"] == "rejected" and old["error"]["code"] == "NO_CHOICE" and not old["legs"],
                        "Expected original rejection before motion")
            actions.append(dict(key=key, edits=edits, strict=b["outcome"]["strict"]))
            if not b["outcome"]["strict"]:
                failures.append(key)
        x, y = completion(a), completion(b)
        if (x["clean_wait"] and not y["clean_wait"]) or (x["strict"] and not y["strict"]):
            lost.append(key)
        if ((b["outcome"]["dropped"] and not a["outcome"]["dropped"]) or
                (y["multi_load"] and not x["multi_load"])):
            hazards.append(key)
    return dict(actions=actions, drift=drift, matched_failures=failures, new_incidents=hazards, lost=lost)


def report(groups, policy, pairs):
    require(pairs == PAIRS, "Unexpected spelling comparisons")
    shared.verify(groups, policy["arms"], policy["test"])
    scores, clean = {}, {}
    for method, rows in groups.items():
        scores[method] = shared.metrics(rows)
        clean[method] = {s["seed"] for s in shared.summaries(rows) if s["outcome"]["all_clean"]}
    effects = {}
    for a, b in pairs:
        effect = compare(groups[a], groups[b])
        vetoes = ("drift", "matched_failures", "new_incidents", "lost")
        effect["extra_calls"] = scores[b]["calls"] > scores[a]["calls"]
        effect["passed"] = not effect["extra_calls"] and not any(effect[k] for k in vetoes)
        effects[b] = effect
    original = clean["semantic"] & clean["opposite"]
    adjusted = clean["same_ids"] & clean["same_ids_back"]
    gate = dict(original=sorted(original), adjusted=sorted(adjusted),
                gained=sorted(adjusted-original), lost=sorted(original-adjusted),
                supported=(len(adjusted-original) >= policy["minimum_new"] and original <= adjusted
                           and all(v["passed"] for v in effects.values())))
    data = []
    for name, stats in scores.items():
        activity = effects.get(name, {}).get("actions", [])
        data.append(dict(method=name, n=stats["n"], matches=len(activity),
                         matched_strict=sum(v["strict"] for v in activity),
                         **{k: stats[k] for k in ("strict", "clean_wait", "all_clean", *shared.TASKS,
                                                "rejected", "calls", "input_tokens", "output_tokens")}))
    return table(data), dict(policy=fingerprint(policy), records=review.digest(groups), gate=gate, effects=effects)


if __name__ == "__main__":
    shared.run("equivalent", (), (), TEST, PAIRS, prepare=prepare, evaluate=report)
