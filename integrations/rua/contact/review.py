"""Use a frozen model as an offline interface reviewer, with a finite set of edit choices."""

import hashlib
import json
import math
from collections import Counter

from ..report import require
from ..rsi import fingerprint
from .choices import HINTS
from .evidence import usage
from .inference import checkpoint, rgb_digest

REVIEW = """Review development failures of a robot operator. Select a single instruction change to try next.
An offline tester will rerun every case. Return only one exact edit key from the options.
Do not generate robot commands, code, punctuation or explanation."""
ROUNDS = 4


def key(r):
    return str(r["seed"])+"-"+r.get("language", "fixed")


def eligible(r):
    return r["outcome"].get("initial_m", 1) >= .05


def stats(rows):
    return dict(wins=[key(r) for r in rows if r["outcome"]["strict"]],
                drops=[key(r) for r in rows if r["outcome"]["dropped"]],
                eligible=sum(eligible(r) for r in rows), **usage(rows))


def compare(before, candidate):
    def identity(rows):
        return [(key(r), r["instruction"], r["turns"][0]["tree"]["scene"], r["turns"][0]["rgb"]) for r in rows]
    require(identity(before) == identity(candidate), "Reviewer operands must be paired")
    a, b = stats(before), stats(candidate)
    plus = sorted(set(b["wins"])-set(a["wins"]))
    minus = sorted(set(a["wins"])-set(b["wins"]))
    drops = sorted(set(b["drops"])-set(a["drops"]))
    cap = 2 if plus else 1.10
    cost = all(b[k] <= cap*a[k] for k in ("input_tokens", "output_tokens"))
    cheaper = b["output_tokens"]*100 <= a["output_tokens"]*95 and b["calls"]-b["valid"] <= a["calls"]-a["valid"]
    accept = not minus and not drops and cost and bool(plus or cheaper)
    return dict(accept=accept, gains=plus, losses=minus, new_drops=drops, cost=cost, stats=b)


def message(failures, options, edits, index):
    counts = Counter()
    for row in failures:
        o = row["outcome"]
        for turn in row["turns"]:
            value = turn.get("receipt", turn["check"])
            if "error" in value:
                counts[value["error"]["code"]] += 1
        if row["task"] == "pick" and not o["lifted"]:
            counts["no lift"] += 1
        if o.get("high") and not o.get("held"):
            counts["not held at height"] += 1
        if o.get("dropped"):
            counts["dropped"] += 1
        if o.get("first") is False:
            counts["no correct first lift"] += 1
        if o.get("clear") is False:
            counts["not clear at end"] += 1
    # Rotate across failing tasks. Never use a solution or ask the reviewer for actions.
    tasks = sorted({r["task"] for r in failures})
    case = next(r for r in failures if r["task"] == tasks[index % len(tasks)])
    example = dict(request=case["instruction"], attempts=[
        dict(wrote=t["generation"]["raw"][:180], status=t.get("receipt", t["check"])["status"])
        for t in case["turns"][:4]])
    text = json.dumps(dict(failures=len(failures), symptoms=dict(sorted(counts.items())), example=example,
                           active=edits, options={k: HINTS[k] for k in options}),
                      separators=(",", ":"), ensure_ascii=False)
    return text, case["turns"][0]["rgb"]


def select(rows, candidates, propose, evaluate, check):
    """Both live fitting and offline verification follow the identical decision graph."""
    selected, rounds, tried = [], [], set()
    check(rows, selected)
    initial = stats(rows)
    for index in range(ROUNDS):
        failures = [r for r in rows if eligible(r) and not r["outcome"]["strict"]]
        options = sorted(set(candidates)-tried)
        if not failures or not options:
            break
        text, rgb = message(failures, options, selected, index)
        response = propose(index, text, rgb)
        require(0 < response["output_tokens"] <= checkpoint()["budget"] and response["input_tokens"] > 0
                and 0 <= response["seconds"] < math.inf, "Invalid review generation")
        choice = response["raw"].strip()
        rec = dict(rgb=rgb, user_sha256=hashlib.sha256(text.encode()).hexdigest(), generation=response)
        if choice in options:
            tried.add(choice)
            edits = selected+[choice]
            method = f"trial{index+1}"
            candidate = evaluate(method, edits)
            check(candidate, edits)
            rec.update(method=method, edits=edits, **compare(rows, candidate))
            if rec["accept"]:
                selected, rows = edits, candidate
        else:
            rec.update(accept=False, reason="unrecognized edit")
        rounds.append(rec)
    return dict(reviewer=checkpoint(), system=fingerprint(REVIEW), options={k: HINTS[k] for k in candidates},
                initial=initial, rounds=rounds, selected=selected, final=stats(rows))


def live(agent, folder):
    def review(index, text, rgb):
        path = folder/f"review-{index+1}.json"
        from ..rsi import read_json
        from .fetch_improve import save_record
        if not path.is_file():
            png = (folder/"images"/(rgb+".png")).read_bytes()
            require(rgb_digest(png) == rgb, "Wrong reviewer image")
            reply = agent(REVIEW, text, png)
            save_record(path, dict(text=text, rgb=rgb, reply=reply))
        record = read_json(path)
        require(record["text"] == text and record["rgb"] == rgb, "Changed reviewer input")
        print("Reviewer", index+1, repr(record["reply"]["raw"]), flush=True)
        return record["reply"]
    return review


def methods(rules):
    return [r["method"] for r in rules["rounds"] if "method" in r]


def verify(groups, rules, candidates, check):
    """Rebuild the exact prompts, order, rejected edits and acceptance criteria."""
    def review(index, text, rgb):
        return rules["rounds"][index]["generation"]
    result = select(groups["menu"], candidates, review, lambda method, edits: groups[method], check)
    require(result == rules, "Changed reviewer proposal or decision")
    return result


def packed(groups):
    for name, rows in groups.items():
        for row in rows:
            yield dict(method=name, row=row)


def collect(records):
    groups = {}
    for record in records:
        groups.setdefault(record["method"], []).append(record["row"])
    return groups


def digest(groups):
    """Keep validation memory bounded on full control traces."""
    return fingerprint([(name, [fingerprint(row) for row in rows]) for name, rows in groups.items()])


def verify_views(groups, neutral="gray"):
    original = next(iter(groups.values()))
    for name, rows in groups.items():
        require(len(rows) == len(original), "Missing pairs")
        for a, b in zip(original, rows):
            t, u = a["turns"][0], b["turns"][0]
            require(key(a) == key(b) and a["instruction"] == b["instruction"] and
                    t["tree"]["scene"] == u["tree"]["scene"] and
                    (t["rgb"] == u["rgb"]) == (name != neutral), "Different initial conditions")
