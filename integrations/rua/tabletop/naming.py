"""Ask RUA for a short name per reusable program using only verified development histories."""

import argparse
import json
import math
import re
from pathlib import Path

from ..contact import review
from ..contact.inference import Inference, checkpoint
from ..report import read, require
from ..rsi import fingerprint, read_json, save
from . import lessons
from .calibration import ROOT

ROLE = """Name a verified parameterized robot action for another operator.
Read its abstract movements and examples of past user requests.
Return ONE short English verb describing the purpose. Use only lowercase letters.
No arguments, punctuation, explanation or code. Avoid names already in use."""
NAMES = Path(__file__).with_name("names.json")


def histories(root):
    from . import lesson_study
    controls = lesson_study.reference(root)
    programs = review.collect(read(root/"script-development.jsonl.gz"))["moves"]
    templates, sources = lessons.derive(programs, controls["attributes"])
    requests = {r["seed"]: r["instruction"] for r in programs}
    result = []
    for spec in templates:
        examples = [s for s in sources if dict(order=s["order"], targets=s["targets"]) == spec]
        texts = {}
        for s in examples:
            text = requests[s["seed"]]
            texts.setdefault("en" if text.isascii() else "zh", text)
        result.append(dict(pattern=spec, historical_requests=list(texts.values()), verified=len(examples),
                           source_seeds=[s["seed"] for s in examples]))
    return result


def derive(history, generate):
    names, decisions = [], []
    for i, record in enumerate(history, 1):
        data = dict(order=record["pattern"]["order"], targets=record["pattern"]["targets"],
                    examples=record["historical_requests"], reserved=names[:])
        prompt = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        gen = generate(i-1, prompt)
        require(0 < gen["output_tokens"] <= checkpoint()["budget"] and gen["input_tokens"] > 0 and
                math.isfinite(gen["seconds"]) and gen["seconds"] >= 0, "Invalid model name proposal")
        word = gen["raw"].strip()
        valid = bool(re.fullmatch("[a-z]{2,20}", word)) and word not in names
        name = word if valid else "pattern"+str(i)
        names.append(name)
        decisions.append(dict(prompt=prompt, generation=gen, accepted=valid, name=name))
    return dict(history=history, role=ROLE, operator=checkpoint(), decisions=decisions, names=names)


def audit(root):
    data = read_json(root/"naming.json")
    expected = derive(histories(root), lambda i, _: data["decisions"][i]["generation"])
    require(data == expected and data["names"] == read_json(NAMES), "Changed name or example")
    print("Learned names", data["names"], fingerprint(data))
    return data


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("generate", "audit"))
    p.add_argument("--model", type=Path)
    p.add_argument("--root", type=Path, default=ROOT)
    args = p.parse_args()
    if args.mode == "generate":
        records = histories(args.root)
        with Inference(args.model) as agent:
            data = derive(records, lambda _, prompt: agent.review(ROLE, prompt))
        save(args.root/"naming.json", data)
        save(NAMES, data["names"])
    audit(args.root)


if __name__ == "__main__":
    main()
