"""Learn a stopping suggestion from rejected drafts. Offline only, no controller or inference."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from . import diagnose, inventory, records
from .report import HERE, require, table
from .rsi import fingerprint, read_json, save
from .scorecard import assess

DEVELOPMENT = tuple(s for s in records.STUDIES if s != "approach")
EXCLUDE = {"push", "finish", "fetch", "refined", "pressure", "panels", "timers", "reselect"}
TEST = tuple(s for s in records.STUDIES if s not in EXCLUDE)
CODES = {"ARITY", "BATCH", "BUDGET", "LIMIT", "NO_CHOICE", "NO_REFERENCE", "OP", "PLANE",
         "PROJECTED_BLOCKED", "PROJECTED_OCCUPIED", "ROLE", "SELF_REFERENCE", "SYNTAX", "UNIT"}
SUPPORT = 12
METHODS = ("all", "code", "scoped")


def refused(turn):
    """A recorded preflight refusal. Unknown dispatch state must never qualify."""
    if "receipt" in turn or turn.get("cost") is not None:
        return False
    event = turn.get("result") or turn.get("check")
    return (isinstance(event, dict) and event.get("status") == "rejected"
            and isinstance(event.get("error"), dict) and bool(event["error"].get("code"))
            and event.get("legs", []) == []
            and not {"after", "request_id", "receipt", "reports", "elapsed_ms"}.intersection(event))


def key(prefix):
    """Features available when the client sees the rejection, with no outcome or future inputs."""
    current = prefix[-1]
    if not refused(current) or any(diagnose.decision(t)["status"] in diagnose.PROBLEMS for t in prefix[:-1]):
        return None
    code = diagnose.decision(current)["error"]["code"]
    if code not in CODES:
        return None
    return (code, current["tree"]["profile"], "result" if current.get("result") else "check",
            "opening" if len(prefix) == 1 else "later")


def unchanged(turn, initial):
    return (refused(turn) and turn["tree"] == initial["tree"] and turn["rgb"] == initial["rgb"])


def advanced(turn):
    receipts = [turn.get("receipt"), *(leg.get("receipt") for leg in (turn.get("result") or {}).get("legs", []))]
    cost = turn.get("cost") or {}
    receipts.append(cost.get("receipt"))
    return any(r and r.get("elapsed_ms", 0) > 0 for r in receipts)


@dataclass(frozen=True)
class Example:
    seed: int
    features: tuple
    calls: int
    inputs: int
    outputs: int
    unchanged: bool
    advanced: bool
    strict: bool
    case: tuple


def extract(row, strict, case):
    turns = row["turns"]
    for i, turn in enumerate(turns[:-1]):
        if diagnose.decision(turn)["status"] not in diagnose.PROBLEMS:
            continue
        features = key(turns[:i+1])
        if not features:
            return None
        rest = turns[i+1:]
        return Example(row["seed"], features, len(rest),
                       sum(t["generation"]["input_tokens"] for t in rest),
                       sum(t["generation"]["output_tokens"] for t in rest),
                       all(unchanged(t, turn) for t in rest), any(advanced(t) for t in rest), strict, case)


def collect(study, root, development):
    rows, identities = [], set()
    eligible = calls = 0
    for method, context, lang, item, row in records.cases(study, root, development=development):
        case = (study, method, context, lang, str(item))
        require(case not in identities, "Duplicate case")
        identities.add(case)
        score = assess(study, row)
        if not score.eligible:
            continue
        eligible += 1
        calls += len(row["turns"])
        sample = extract(row, score.strict, case)
        if sample:
            rows.append(sample)
    return rows, dict(episodes=len(identities), eligible=eligible, calls=calls)


def learn(rows, width):
    by_key = defaultdict(list)
    for r in rows:
        by_key[r.features[:width]].append(r)
    return [dict(key=list(k), seeds=len({r.seed for r in group}), episodes=len(group))
            for k, group in sorted(by_key.items())
            if len({r.seed for r in group}) >= SUPPORT and all(r.unchanged for r in group)]


def fit(root=HERE):
    rows, sources = [], {}
    for study in DEVELOPMENT:
        samples, counts = collect(study, root, True)
        rows.extend(samples)
        path = records.directory(study, root)/(study+"-development.jsonl.gz")
        sources[study] = dict(**counts, refusals=len(samples), archive_sha256=inventory.digest(path))
    return dict(sources=sources, support=SUPPORT, codes=sorted(CODES), test=list(TEST),
                code=learn(rows, 1), scoped=learn(rows, 4))


def suggested(features, policy):
    """No continuation, seed, session, task or score argument is accepted here."""
    if not features:
        return ()
    names = ["all"]
    if any(row["key"] == list(features[:1]) for row in policy["code"]):
        names.append("code")
    if any(row["key"] == list(features) for row in policy["scoped"]):
        names.append("scoped")
    return names


def compare(rows, policy):
    counts, exceptions = {}, []
    for method in METHODS:
        counts[method] = Counter(refusals=len(rows), followups=sum(r.calls for r in rows), stopped=0,
                                 unchanged=0, avoidable_calls=0, avoidable_input=0, avoidable_output=0,
                                 contrary=0, advanced=0, contrary_strict=0)
    for row in rows:
        methods = suggested(row.features, policy)
        for method in methods:
            c = counts[method]
            c["stopped"] += 1
            if row.unchanged:
                c.update(unchanged=1, avoidable_calls=row.calls, avoidable_input=row.inputs, avoidable_output=row.outputs)
            else:
                c.update(contrary=1, advanced=int(row.advanced), contrary_strict=int(row.strict))
        if not row.unchanged:
            exceptions.append(dict(case=list(row.case), key=list(row.features), stopped=methods,
                                   advanced=row.advanced, strict=row.strict))
    return counts, exceptions


def screen(counts):
    return counts["contrary"] == 0 and counts["followups"] > 0 and 10*counts["avoidable_calls"] >= counts["followups"]


def evaluate(root, policy):
    declarations = inventory.plan()
    summary, exceptions, sources = [], [], {}
    totals = {m: Counter() for m in METHODS}
    for study in TEST:
        rows, counts = collect(study, root, False)
        require(counts["episodes"] == int(declarations[study]["episodes"]), "Study is incomplete")
        sources[study] = inventory.digest(records.directory(study, root)/(study+".jsonl.gz"))
        comparison, contrary = compare(rows, policy)
        for method, result in comparison.items():
            summary.append(dict(study=study, rule=method, **counts, **result))
            totals[method].update(result)
        exceptions.extend(contrary)
    # Do not sum task scores across rigs. Only count computational work and vetoes.
    workload = {}
    for method, result in totals.items():
        workload[method] = dict(followups=result["followups"], avoidable_calls=result["avoidable_calls"],
                                contrary=result["contrary"], eligible=screen(result))
    return summary, dict(policy=fingerprint(policy), archives=sources, workload=workload, cases=exceptions)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", choices=("development", "comparison"))
    parser.add_argument("--root", type=Path, default=HERE)
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--write", action="store_true")
    output.add_argument("--check", action="store_true")
    args = parser.parse_args()
    folder = args.root/"rsi"
    path = folder/"redraft-policy.json"
    policy = fit(args.root)
    if args.split == "development":
        if args.write:
            save(path, policy)
        if args.check:
            require(policy == read_json(path), "Changed development evidence or retry rule")
        for k in METHODS[1:]:
            print(k, len(policy[k]), "keys", sum(row["episodes"] for row in policy[k]), "development matches")
        return
    require(policy == read_json(path), "Missing or changed sealed policy")
    rows, detail = evaluate(args.root, policy)
    summary, ledger = folder/"redraft.csv", folder/"redraft.json"
    if args.write:
        with summary.open("x", encoding="utf-8", newline="") as f:
            f.write(table(rows))
        save(ledger, detail)
    if args.check:
        require(read_json(ledger) == detail and summary.read_text(encoding="utf-8") == table(rows),
                "Changed comparison or veto")
    for k, result in detail["workload"].items():
        print(k, result)


if __name__ == "__main__":
    main()
