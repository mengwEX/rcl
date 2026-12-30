"""Let the operator reconsider its most frequently unsuccessful verb, using development only."""

import argparse
import json
import math
import re
from pathlib import Path

from rcl import macro

from ..contact import review
from ..contact.inference import Inference, checkpoint
from ..report import read, require
from ..rsi import fingerprint, read_json, save
from . import naming, relations
from .calibration import ROOT

ROLE = """You maintain a small vocabulary of useful robot programs. Another operator often selects one of
your verbs in failed trials. Pick a more specific replacement based on what its successful users requested
and how its destinations relate to the loads. Distinguish this purpose from the other programs.
Give ONE new short English verb in lowercase. No punctuation, explanation or code. Avoid all reserved words."""
VERBS = Path(__file__).with_name("verbs.json")
ARMS = ("semantic", "opposite")


def counts(names, groups):
    """Count the first verb attempted, even if the rest of the application was rejected."""
    results = {k: dict(attempted=0, unsuccessful=0) for k in names}
    ignored = 0
    for arm in ARMS:
        for record in groups[arm]:
            m = macro.CALL.fullmatch(record["turns"][0]["generation"]["raw"].strip())
            word = m[2].split(",")[0].strip() if m else None
            if word not in results:
                ignored += 1
                continue
            results[word]["attempted"] += 1
            results[word]["unsuccessful"] += int(not record["outcome"]["strict"])
    return dict(verbs=results, unrecognized=ignored)


def derive(history, prefs, feedback, generate):
    names = history["names"]
    word = min(names, key=lambda k: (-feedback["verbs"][k]["unsuccessful"], k))
    require(feedback["verbs"][word]["unsuccessful"] > 0, "No failed attempts to review")
    evidence = history["history"][names.index(word)]
    data = dict(replace=word, trials=feedback["verbs"][word], past_requests=evidence["historical_requests"],
                program=evidence["pattern"], target_slots=prefs[word],
                legend="A slot labeled x or y matches the tag of that load. Unlabeled means no tag.",
                other_programs={w: v["pattern"] for w, v in zip(names, history["history"]) if w != word},
                reserved=names)
    prompt = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    generation = generate(prompt)
    require(0 < generation["output_tokens"] <= checkpoint()["budget"] and generation["input_tokens"] > 0 and
            math.isfinite(generation["seconds"]) and generation["seconds"] >= 0, "Invalid verb proposal")
    answer = generation["raw"].strip()
    accepted = bool(re.fullmatch("[a-z]{2,20}", answer)) and answer not in names
    revised = {k: answer if accepted and k == word else k for k in names}
    return dict(prior=fingerprint(history), feedback=feedback, replace=word, role=ROLE, prompt=prompt,
                operator=checkpoint(), generation=generation, accepted=accepted, revised=revised)


def inputs(root):
    history = naming.audit(root)
    prefs = relations.audit(root)["preferences"]
    rows = review.collect(read(root/"spelling-development.jsonl.gz"))
    policy = read_json(root/"spelling-policy.json")
    require(review.digest(rows) == policy["records"], "Spelling history changed")
    return history, prefs, counts(history["names"], rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("generate", "audit"))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--model", type=Path)
    args = parser.parse_args()
    values = inputs(args.root)
    target = args.root/"purpose.json"
    if args.mode == "generate":
        with Inference(args.model) as agent:
            derived = derive(*values, lambda prompt: agent.review(ROLE, prompt))
        save(target, derived)
        save(VERBS, derived["revised"])
    stored = read_json(target)
    expected = derive(*values, lambda _: stored["generation"])
    require(expected == stored and stored["revised"] == read_json(VERBS), "Revised vocabulary changed")
    print(stored["feedback"], stored["revised"], stored["accepted"])


if __name__ == "__main__":
    main()
