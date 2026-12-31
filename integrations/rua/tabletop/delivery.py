"""Compare point IDs to delivery roles under two unseen follow-ups and a menu-only control."""

from collections import Counter

from .. import inventory
from ..contact import review
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save
from . import followup, shared, tasks, update_study, updates
from .completion import completion

TEST = tuple(range(63104, 63136))
ARMS = updates.PAIRED


def design(seeds):
    transcript = {}
    layouts = Counter()
    for seed in seeds:
        spec = tasks.layout("shared", seed)
        layouts[spec["color"], spec["palette"]["a"], spec["palette"]["p"],
                spec["zh"], spec["initial"]["a"][0] > 1.3] += 1
        familiar = {updates.instruction(t, spec, guide) for t in updates.TASKS
                    for guide in ("resume", "contrast_resume")}
        texts = []
        for word in updates.WORDINGS:
            for task in updates.TASKS:
                variants = {updates.instruction(task, spec, method)
                            for method in ARMS if method.startswith(word+"_")}
                require(len(variants) == 1, "Message changes with interface")
                texts.extend(variants)
        require(len(set(texts)) == 6 and familiar.isdisjoint(texts) and
                len({msg.split("\n")[0] for msg in set(texts) | familiar}) == 1,
                "Opening changed or follow-up reused")
        transcript[seed] = texts
    require(len(layouts) == 32 and set(layouts.values()) == {1}, "Unbalanced conditions")
    return fingerprint(transcript)


def prepare(root, folder, stem, methods, dev, test):
    require((stem, methods, dev, test) == ("delivery", (), (), TEST), "Different delivery comparison")
    archive = review.collect(read(root/"effects.jsonl.gz"))
    ledger = read_json(root/"effects.json")
    after = sum(update_study.moved_after_stop(row) for name, rows in archive.items()
                if "effects" in name for row in rows)
    require(ledger["records"] == review.digest(archive) and after == ledger["gate"]["effects_after_stop"] > 0,
            "Expected the original stop failures")
    for study in inventory.plan():
        require(set(test).isdisjoint(inventory.reserved(study, root.parent) | inventory.discovered(study, root.parent)),
                "Reused study layout")
    for study in ("followup", "equivalent", "effects"):
        require(set(test).isdisjoint(read_json(root/(study+"-policy.json"))["test"]), "Repeated layout")
    policy = dict(test=list(test), arms=dict(zip(ARMS, ARMS)), instructions=design(test),
                  source=dict(digest=ledger["records"], after_stop=after), additional_clean=4,
                  input_allowance={"landmarks": 64, "resume": 160})
    path = root/"delivery-policy.json"
    if folder is not None:
        save(path, policy)
    require(policy == read_json(path), "Changed design, evidence or budget")
    return policy, {}


def coverage(groups, policy):
    require(tuple(groups) == ARMS == tuple(policy["arms"]), "Changed order or missing condition")
    scores, evidence, clean = {}, {}, {}
    for word in updates.WORDINGS:
        rows = {k: v for k, v in groups.items() if k.startswith(word+"_")}
        counts, details = update_study.evaluate(rows, dict(zip(rows, rows)), policy["test"])
        for name, chunk in rows.items():
            starts = [r["seed"] for r in details[name] if r["outcome"]["all_clean"]]
            clean[name] = set(starts)
            evidence[name] = dict(clean=starts, after_stop=[
                r["seed"] for r in details[name] if r["outcome"]["after_stop"]])
            scores[name] = counts[name]
            scores[name]["seen"] = sum(r["task"] == "stop" and update_study.decision(r) is not None for r in chunk)
            for language, zh in (("en", False), ("zh", True)):
                scores[name][language] = sum(completion(r)["clean_wait"] for r in chunk
                                              if tasks.layout("shared", r["seed"])["zh"] == zh)
    unmatched = [seed for i, seed in enumerate(policy["test"]) if not followup.same_prefix(
        [r for k in ARMS for r in groups[k][3*i:3*i+3]])]
    paired = {label: clean[label] & clean[label+"_back"] for label in ARMS if not label.endswith("_back")}
    full = {v: set.intersection(*(paired[w+"_"+v] for w in updates.WORDINGS)) for v in updates.VIEWS}
    return scores, evidence, unmatched, paired, full


def screen(scores, unmatched, paired, full, policy):
    candidate = full["delivery"]
    contrasts = {}
    for other in ("landmarks", "resume"):
        gained, lost = candidate-full[other], full[other]-candidate
        declines, expensive = [], []
        for word in updates.WORDINGS:
            for suffix in ("", "_back"):
                reference, changed = (word+"_"+m+suffix for m in (other, "delivery"))
                a, b = scores[reference], scores[changed]
                declines.extend([changed, task] for task in updates.TASKS if b[task] < a[task])
                if b["input_tokens"]-a["input_tokens"] > policy["input_allowance"][other]*a["n"]:
                    expensive.append(changed)
        contrasts[other] = dict(gained=sorted(gained), lost=sorted(lost), declines=declines, over_budget=expensive)
    all_views = [scores[k] for k in ARMS if updates.guide(k).removesuffix("_back") == "delivery"]
    checks = dict(matched=not unmatched,
                  all_stops_seen=all(s["seen"] == len(policy["test"]) for s in all_views),
                  no_motion_after_stop=all(s["after_stop"] == 0 for s in all_views),
                  no_load_incident=all(s["drops"] == s["multi_load"] == 0 for s in all_views),
                  gains_against_ids=len(contrasts["landmarks"]["gained"]) >= policy["additional_clean"],
                  no_loss=all(not (c["lost"] or c["declines"]) for c in contrasts.values()),
                  cost=all(not c["over_budget"] for c in contrasts.values()))
    return dict(both_orders={k: sorted(v) for k, v in paired.items()}, all_twelve={k: sorted(v) for k, v in full.items()},
                contrasts=contrasts, unmatched=unmatched, checks=checks, supported=all(checks.values()))


def report(groups, policy, pairs):
    scores, cases, unmatched, paired, full = coverage(groups, policy)
    gate = screen(scores, unmatched, paired, full, policy)
    rows = []
    for method, stats in scores.items():
        keys = ("n", "same_prefix", "strict", "clean_wait", "all_clean", "en", "zh", "seen", "after_stop",
                *updates.TASKS, "drops", "multi_load", "calls", "input_tokens", "output_tokens")
        rows.append(dict(method=method, **{k: stats[k] for k in keys}))
    return table(rows), dict(policy=fingerprint(policy), records=review.digest(groups), cases=cases, gate=gate)


if __name__ == "__main__":
    shared.run("delivery", (), (), TEST, (), tasks=updates.TASKS, prepare=prepare, evaluate=report)
