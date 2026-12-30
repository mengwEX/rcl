"""Bounded feedback loop for RUA's compact action guide. Never modifies a driver or grammar."""

import argparse
import gzip
import hashlib
import json
import os
import re
import subprocess
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path

from . import grouping
from .gestures import prepare
from .operator import BUDGET, MODEL, REVISION, Operator
from .report import HERE, read, require

BASE = grouping.SYSTEM.format(rule=grouping.FORMAT["prefix"][0], example=grouping.FORMAT["prefix"][1])
DEV = grouping.SEEDS
LIMIT = 2
CALL = re.compile(r"(?:left|right)\.hand\.(?:move_mm\([a-z]+,[0-9]+\)|(?:index|middle)\.curl_pct\([0-9]+\))")
ROOT = HERE/"rsi"
TIMING = """
One after another, in order, 按顺序 or 逐个: put each action on its own line. Do not use parallel
for an ordered list, even if different parts could move together.
Simultaneously or 同时: put only the actions requested together in one parallel group.
Actions after the group stay on separate lines in the order requested."""


def fingerprint(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def save(path, data):
    with path.open("x", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False, allow_nan=False)
        f.write("\n")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_rows(path, rows):
    with gzip.GzipFile(filename=str(path), mode="xb", mtime=0) as stream:
        for row in rows:
            text = json.dumps(row, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
            stream.write((text+"\n").encode())


def baseline(root=HERE):
    rows = list(read(root/"grouping.jsonl.gz"))
    require([r["seed"] for r in rows] == list(DEV), "Expected all development pairs in order")
    for row in rows:
        require(row["task"] == grouping.task(row["seed"]), "Changed trusted development reference")
        require(row["model"] == MODEL and row["revision"] == REVISION, "Changed base operator")
    return [dict(view=r["view"], result=r["runs"]["prefix"]) for r in rows]


def issue(result):
    """Separate syntax, plan structure, and physical failures. Only a timing error can change this guide."""
    if result["passed"]:
        return "pass"
    if result["check"]["status"] != "valid":
        return "reject."+result["check"]["error"]["code"]
    if result.get("difference"):
        return "plan."+"+".join(result["difference"]["fields"])
    return "execution"


def propose(rows, tried):
    """Use only known-good calls from a development reference. Never copy text from a model response."""
    require([r["view"]["seed"] for r in rows] == list(DEV), "Development set only")
    groups = defaultdict(list)
    for r in rows:
        if issue(r["result"]) != "plan.group_width":
            continue
        seed = r["view"]["seed"]
        calls = CALL.findall(grouping.task(seed)["source"])[:2]
        if len(calls) != 2:
            continue
        shape = "+".join(c.split("(")[0].split(".")[-1] for c in calls)
        if shape not in tried:
            groups[shape].append((seed, calls))
    if not groups:
        return None
    shape = min(groups, key=lambda s: (-len(groups[s]), groups[s][0][0]))
    seed, (a, b) = groups[shape][0]
    example = (f"\nOne after another / 按顺序 (never use parallel here):\n{a}\n{b}"
               f"\nThe same actions simultaneously / 同时:\nparallel({a},{b})")
    return dict(shape=shape, count=len(groups[shape]), example_seed=seed, example=example)


def stats(rows):
    results = [r["result"] for r in rows]
    return dict(n=len(rows), passed=sum(r["passed"] for r in results),
                outcomes=dict(sorted(Counter(map(issue, results)).items())),
                **{key: sum(r["generation"][key] for r in results) for key in ("input_tokens", "output_tokens")})


def evaluate(old, new, base):
    require([x["view"] for x in old] == [x["view"] for x in new] == [x["view"] for x in base],
            "Views or seeds changed")
    gained, lost = [], []
    for a, b in zip(old, new):
        if a["result"]["passed"] != b["result"]["passed"]:
            (gained if b["result"]["passed"] else lost).append(a["view"]["seed"])
    initial, current = stats(base), stats(new)
    cost_ok = (current["input_tokens"] <= initial["input_tokens"]+128*len(new)
               and 100*current["output_tokens"] <= 105*initial["output_tokens"])
    return dict(stats=current, gained=gained, lost=lost, cost_ok=cost_ok,
                accept=bool(gained and not lost and cost_ok))


def model_messages(role, view, image):
    names = json.dumps(view["available"], separators=(",", ":"))
    text = f"Available calls and default durations (ms): {names}\nInstruction: "+view["instruction"]
    return [dict(role="system", content=[dict(type="text", text=role)]),
            dict(role="user", content=[dict(type="image", image=image), dict(type="text", text=text)])]


def completed(folder, roles, views):
    """Accept only a contiguous prefix of complete responses to identical frozen inputs."""
    require(read_json(folder/"roles.json") == roles and read_json(folder/"views.json") == views,
            "Cannot resume with a different prompt or view")
    count = 0
    for index, view in enumerate(views):
        path = folder/f"{view['seed']}.json"
        if not path.exists():
            continue
        require(count == index, "Gap in the recorded generations")
        answers = read_json(path)
        require(answers.keys() == roles.keys(), "Incomplete paired response")
        for answer in answers.values():
            require(isinstance(answer["raw"], str) and 0 < answer["output_tokens"] <= BUDGET
                    and answer["input_tokens"] > 0 and answer["seconds"] >= 0, "Incomplete response")
        count += 1
    return count


def generate(folder, model, resume=False):
    from PIL import Image
    roles = read_json(folder/"roles.json")
    views = read_json(folder/"views.json")
    first = completed(folder, roles, views) if resume else 0
    if first:
        print("Preserved", first, "existing answers", flush=True)
    if first == len(views):
        return
    operator = Operator(model)
    for i, item in enumerate(views[first:], first):
        seed = item["seed"]
        image = Image.open(folder.parent/"images"/f"{seed}.png").convert("RGB")
        require(hashlib.sha256(image.tobytes()).hexdigest() == item["rgb"], "Changed RGB")
        order = list(roles) if (i//2+i) % 2 else reversed(roles)
        responses = {key: asdict(operator.generate(model_messages(roles[key], item, image))) for key in order}
        save(folder/f"{seed}.json", responses)
        if (i+1) % 10 == 0:
            print(folder.name, i+1, flush=True)


def infer(args, name, roles, views):
    folder = args.folder/name
    cmd = [str(args.model_python), "-m", "integrations.rua.rsi", "generate", "--folder", str(folder)]
    if args.resume:
        completed(folder, roles, views)
        cmd.append("--resume")
    else:
        folder.mkdir()
        save(folder/"roles.json", roles)
        save(folder/"views.json", views)
    if args.model:
        cmd.extend(["--model", str(args.model)])
    subprocess.run(cmd, check=True)
    return [read_json(folder/f"{v['seed']}.json") for v in views]


def measure(chunk):
    from rcl.sim import Humanoid
    robot, deck = chunk
    with Humanoid("stand", robot, deck[0][0]["seed"]) as sim:
        rows = []
        for view, response, reference in deck:
            require(0 < response["output_tokens"] <= BUDGET, "Generation exceeded budget")
            result = grouping.execute(sim, view["seed"], "prefix", response, reference)
            rows.append(dict(view=view, result=result))
    return rows


def simulate(views, answers, references, workers, robot="h1hand"):
    deck = list(zip(views, answers, references, strict=True))
    chunks = [(robot, deck[i:i+12]) for i in range(0, len(deck), 12)]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return [row for chunk in pool.map(measure, chunks) for row in chunk]


def dev_rounds(args, fit=False, replay=False):
    """Recompute every nomination, comparison and decision from archived traces, or run the search."""
    base = baseline()
    views = [r["view"] for r in base]
    refs = [grouping.task(seed)["source"] for seed in DEV]
    if fit:
        args.root.mkdir(parents=True, exist_ok=False)
        prepare(args.folder/"images", DEV, grouping.task)
        require(views == [read_json(args.folder/"images"/f"{s}.json") for s in DEV], "Development inputs changed")
    ledger = dict(model=MODEL, revision=REVISION, baseline=stats(base), observations=fingerprint(views),
                  original=BASE, rounds=[])
    incumbent, role, tried = base, BASE, set()
    for n in range(1, LIMIT+1):
        proposal = propose(incumbent, tried)
        if not proposal:
            break
        tried.add(proposal["shape"])
        card = role+proposal["example"]
        path = args.root/f"round-{n}.jsonl.gz"
        if fit:
            raw = infer(args, f"round-{n}", {"candidate": card}, views)
            trial = simulate(views, [r["candidate"] for r in raw], refs, args.workers)
            save_rows(path, trial)
        else:
            trial = list(read(path))
            if replay:
                raw = [r["result"]["generation"] for r in trial]
                require(simulate(views, raw, refs, args.workers) == trial, "Development replay changed")
        comparison = evaluate(incumbent, trial, base)
        ledger["rounds"].append(dict(proposal=proposal, card_sha256=fingerprint(card),
                                     records_sha256=fingerprint(trial), **comparison))
        if comparison["accept"]:
            incumbent, role = trial, card
        if fit:
            print(n, json.dumps(comparison), flush=True)
    ledger.update(selected=role, selected_sha256=fingerprint(role), selected_stats=stats(incumbent))
    if fit:
        save(args.root/"frozen.json", ledger)
    else:
        require(read_json(args.root/"frozen.json") == ledger, "Selection does not match development evidence")
    return ledger


def wording(args, fit=False, replay=False):
    """Separate fixed follow-up to wrong-target regressions. Preserve the original ledger."""
    ledger = dev_rounds(args)
    require(ledger["selected"] == BASE, "The example search already selected a candidate")
    mistakes = []
    for i, entry in enumerate(ledger["rounds"], 1):
        for row in read(args.root/f"round-{i}.jsonl.gz"):
            seed = row["view"]["seed"]
            if seed in entry["lost"] and "target" in issue(row["result"]):
                mistakes.append([i, seed])
    require(mistakes, "No wrong-target regression to investigate")
    base = baseline()
    views = [r["view"] for r in base]
    refs = [grouping.task(seed)["source"] for seed in DEV]
    card = BASE+TIMING
    path = args.root/"wording.jsonl.gz"
    if fit:
        if not (args.folder/"images").is_dir():
            prepare(args.folder/"images", DEV, grouping.task)
        require(views == [read_json(args.folder/"images"/f"{s}.json") for s in DEV], "Changed inputs")
        raw = infer(args, "wording", {"trial": card}, views)
        trial = simulate(views, [r["trial"] for r in raw], refs, args.workers)
        save_rows(path, trial)
    else:
        trial = list(read(path))
        if replay:
            responses = [r["result"]["generation"] for r in trial]
            require(simulate(views, responses, refs, args.workers) == trial, "Wording replay changed")
    evidence = dict(previous=fingerprint(ledger), wrong_targets=mistakes, card=card, card_sha256=fingerprint(card),
                    records_sha256=fingerprint(trial), **evaluate(base, trial, base))
    if fit:
        save(args.root/"wording.json", evidence)
    else:
        require(read_json(args.root/"wording.json") == evidence, "Changed follow-up or outcomes")
    return evidence


def main():
    os.environ.setdefault("MUJOCO_GL", "egl")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation", choices=("fit", "generate", "audit", "replay", "wording"))
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--folder", type=Path, default=Path("runs/rsi"))
    p.add_argument("--model-python", type=Path, default=Path(".venv-rua/bin/python"))
    p.add_argument("--model", type=Path)
    p.add_argument("--workers", type=int, default=1)
    p.add_argument("--resume", action="store_true", help="Resume an interrupted generate subprocess")
    args = p.parse_args()
    if args.operation == "generate":
        generate(args.folder, args.model, args.resume)
        return
    if args.resume:
        p.error("Use --resume only with generate")
    if args.operation == "wording":
        result = wording(args, fit=True)
        print({k: result[k] for k in ("stats", "gained", "lost", "accept")})
        return
    ledger = dev_rounds(args, fit=args.operation == "fit", replay=args.operation == "replay")
    print("Selected", ledger["selected_sha256"], ledger["selected_stats"])
    if args.operation != "fit" and (args.root/"wording.json").exists():
        followup = wording(args, replay=args.operation == "replay")
        print("Separate timing note", followup["stats"], "Eligible:", followup["accept"])


if __name__ == "__main__":
    main()
