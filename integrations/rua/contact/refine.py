"""A text-only reviewer reads counts, proposes one bounded change and sees its measured costs."""

import hashlib
import json
import math
from collections import Counter

from ..report import require
from ..rsi import fingerprint, read_json
from . import choices, review
from .fetch_improve import save_record
from .inference import checkpoint

ROLE = """You are evaluating user interface designs. Read aggregate measurements from a development set.
Select the option most likely to improve task completion while preserving existing successes.
Reply with exactly ONE uppercase letter from the available list, without punctuation or explanation."""
PROPOSALS = {
    "A": ("effects", "Explain which operations actually change the object state and which only position the arm."),
    "B": ("priority", "List complete operations before low-level motions. Retain all available options."),
    "C": ("shortlist", "Show a shorter menu of complete operations with holding and waiting where applicable."),
    "D": ("source", "Separate executable lines from explanatory text and numeric metadata."),
    "E": ("load", "Show objects near a partly closed gripper to help identify a potential load."),
    "F": ("history", "Show the full ordered history of attempts and statuses to reduce repeated steps."),
    "G": ("progress", "Show distances of all objects to all target points to reveal remaining progress."),
}
ROUNDS = 4


def count_failures(rows):
    counts = Counter()
    for r in rows:
        if not review.eligible(r):
            continue
        o = r["outcome"]
        counts["evaluated"] += 1
        if o["strict"]:
            counts["successful"] += 1
            continue
        counts["failed"] += 1
        counts["dropped"] += int(o["dropped"])
        if "first" in o:
            counts["no lift"] += int(not o["lifts"])
            counts["wrong first lift"] += int(bool(o["lifts"]) and not o["first"])
            counts["unfinished step sequence"] += int(o["stages"] < o["required"])
            counts["not clear of objects at end"] += int(not o["clear"])
        if r["task"] == "pick":
            counts["no lift"] += int(not o["lifted"])
            counts["raised goal not held"] += int(o["high"] and not o["held"])
        if "touched" in o:
            counts["no physical contact"] += int(not o["touched"])
        commands = Counter()
        for turn in r["turns"]:
            if "receipt" not in turn:
                counts["rejected batches"] += 1
                continue
            commands[turn["generation"]["raw"].strip()] += 1
            counts["failed motions"] += int(turn["receipt"]["status"] != "succeeded")
        if "first" in o or r["task"] == "pick":
            counts["approach or reach issued without a lift"] += int(
                any(".approach(" in s or ".reach(" in s for s in commands) and not o["lifted"])
        counts["same command dispatched at least three times"] += int(any(n > 2 for n in commands.values()))
    return dict(sorted(counts.items()))


def problem(rows, tried, proposals, index):
    # The reviewer gets no task text, image, program, calls to execute, IDs or solution.
    measurement = count_failures(rows)
    entries = [k for k in PROPOSALS if k not in tried and
               (k != "E" or any(r["task"] not in ("slide", "push") for r in rows))]
    if not measurement.get("failed") or not entries:
        return None, []
    at = index % len(entries)
    entries = entries[at:]+entries[:at]
    previous = [dict(choice=r["choice"], kept=r["accept"], wins=len(r.get("gains", [])),
                     regressions=len(r.get("losses", [])), extra_drops=len(r.get("new_drops", [])),
                     within_cost=r.get("cost"), valid="method" in r) for r in proposals]
    data = dict(measurements=measurement, earlier_decisions=previous)
    options = "\n".join(k+". "+PROPOSALS[k][1] for k in entries)
    text = (json.dumps(data, ensure_ascii=False, separators=(",", ":"))+"\nAvailable options\n"+
            options+"\nReply with just one available letter.")
    return text, entries


def select(rows, reviewer, run, check):
    check(rows, [])
    initial = review.stats(rows)
    tried, steps, active = set(), [], []
    for index in range(ROUNDS):
        prompt, available = problem(rows, tried, steps, index)
        if prompt is None:
            break
        response = reviewer(index, prompt)
        require(0 < response["output_tokens"] <= checkpoint()["budget"] and response["input_tokens"] > 0 and
                0 <= response["seconds"] < math.inf, "Invalid review call")
        letter = response["raw"].strip()
        note = dict(prompt=prompt, user_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
                    generation=response, choice=letter if letter in available else None)
        if letter in available:
            tried.add(letter)
            proposal = active+[PROPOSALS[letter][0]]
            name = f"trial{index+1}"
            updated = run(name, proposal)
            check(updated, proposal)
            note.update(method=name, edits=proposal, **review.compare(rows, updated))
            if note["accept"]:
                active, rows = proposal, updated
        else:
            note.update(accept=False, reason="unrecognized proposal")
        steps.append(note)
    return dict(reviewer=checkpoint(), role=ROLE, system=fingerprint(ROLE), initial=initial,
                options={k: choices.HINTS[k] for k, _ in PROPOSALS.values()},
                rounds=steps, selected=active, final=review.stats(rows))


def live(agent, folder):
    folder.mkdir(exist_ok=True, parents=True)
    def ask(i, text):
        path = folder/f"proposal-{i+1}.json"
        if not path.exists():
            save_record(path, dict(role=ROLE, text=text, generation=agent.review(ROLE, text)))
        record = read_json(path)
        require(record["role"] == ROLE and record["text"] == text, "Unexpected reviewer checkpoint")
        print("Review", folder.name, i+1, repr(record["generation"]["raw"]), flush=True)
        return record["generation"]
    return ask


def verify(initial, group, ledger, check):
    def ask(i, text):
        return ledger["rounds"][i]["generation"]
    require(list(group) == review.methods(ledger), "Missing or extra proposals")
    actual = select(initial, ask, lambda name, edits: group[name], check)
    require(actual == ledger, "Changed review prompt, failed decision or selection")
