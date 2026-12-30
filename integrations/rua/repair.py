"""Compare ordinary preflight and optional diagnostic feedback on ambiguous malformed groups."""

import argparse
import json
import os
import random
from dataclasses import asdict
from pathlib import Path

from .operator import BUDGET, MODEL, REVISION, Operator
from .report import HERE, read, require, table
from .review import DIRECTIONS, ZH
from .rsi import read_json, save, save_rows, simulate

SEEDS = range(5200, 5296)
CARDS = ("plain", "diagnostic")
RULE = """Write a robot program for a humanoid. Output only executable calls.
Use exactly the requested actions, directions, quantities and order, once each. Use complete part paths.

Your draft failed preflight. Return one complete replacement program, without Markdown.
Only perform actions in the original user instruction. Preserve the requested sides and order.
Copy complete part paths. Use bare millimetres for move_mm, bare percentages for curl_pct,
and ms on explicit durations. Separate consecutive groups with newlines.
Use parallel for independent simultaneous actions."""


def case(seed):
    require(seed in SEEDS, "Unexpected repair case")
    i = seed-SEEDS.start
    missing, zh, direction = i % 2, (i//2) % 2, i//16
    rng = random.Random(seed-missing)
    side = rng.randrange(2)
    digit = (i//4) % 2
    arm = ("left", "right")
    hands = ("左手", "右手")
    fingers = ("index", "middle")
    digits = ("食指", "中指")
    length = rng.choice([34, 44, 54, 64])
    pct = rng.sample([24, 34, 44, 54, 64, 74], 2)
    other = side if (i//8) % 2 else 1-side
    prefix = f"body.stand(2000ms)\n{arm[side]}.hand.move_mm({DIRECTIONS[direction]},{length})\n"
    calls, words = [], []
    for n, hand in enumerate((1-side, other)):
        d = digit ^ n
        calls.append(f"{arm[hand]}.hand.{fingers[d]}.curl_pct({pct[n]})")
        words.append(f"{hands[hand]}{digits[d]}弯到 {pct[n]}%" if zh else
                     f"curl the {arm[hand]} {fingers[d]} finger to {pct[n]}%")
    if zh:
        text = f"站稳 2 秒，把{hands[side]}向{ZH[direction]}移动 {length} 毫米。等手移动完，"
        text += ("同时完成两个动作，"+"，".join(words) if missing else "只做一个动作，"+words[0])+"。"
    else:
        text = f"Stand steadily for 2 seconds. Move the {arm[side]} hand {DIRECTIONS[direction]} {length} mm. "
        text += "Once the movement has finished, "
        text += ("simultaneously "+" and ".join(words) if missing else "only "+words[0])+"."
    return dict(seed=seed, language="zh" if zh else "en", fault="omission" if missing else "wrapper",
                instruction=text, draft=prefix+"parallel("+calls[0]+")", flat=prefix+calls[0],
                reference=prefix+("parallel("+",".join(calls)+")" if missing else calls[0]))


def prepare():
    from rcl.compact import COMPACT
    from rcl.sim import Humanoid

    views = []
    with Humanoid("stand", "h1hand", SEEDS.start) as sim:
        for seed in SEEDS:
            sim.reset(seed)
            task = case(seed)
            token = sim.observe()["snapshot"]
            signatures = [v["signature"] for v in sim.catalog()["calls"].values()]
            args = dict(snapshot=token, source=task["draft"], syntax=COMPACT)
            plain = sim.check(**args)
            extra = sim.check(**args, preview=True)
            require(plain["status"] == "rejected" and extra["error"] == plain["error"]
                    and extra["diagnostic"]["rule"] == "PARALLEL_WIDTH", "Expected the same syntax rejection")
            require(extra.keys() - plain.keys() == {"diagnostic"}, "Unexpected change in rejection")
            compared = sim.compare(token, task["flat"], task["reference"], syntax=COMPACT)
            require(compared["status"] == ("match" if task["fault"] == "wrapper" else "different"),
                    "Ambiguity control changed")
            require(sim.episode.ticks == 0 and sim.observe()["snapshot"] == token, "Motion during preflight")
            views.append(dict(seed=seed, instruction=task["instruction"], draft=task["draft"],
                              signatures=signatures, plain=plain, diagnostic=extra))
    return views


def messages(view, card):
    observation = {k: view[k] for k in ("instruction", "draft", "signatures")}
    observation["check"] = view[card]
    text = json.dumps(observation, ensure_ascii=False, separators=(",", ":"))
    return [dict(role="system", content=[dict(type="text", text=RULE)]),
            dict(role="user", content=[dict(type="text", text=text)])]


def generate(args):
    views = read_json(args.folder/"views.json")
    model = Operator(args.model)
    for index, view in enumerate(views):
        seed = view["seed"]
        require(seed == SEEDS[index], "Unexpected seed order")
        cards = CARDS if (index+index//2) % 2 else reversed(CARDS)
        answers = {k: asdict(model.generate(messages(view, k))) for k in cards}
        save(args.folder/f"{seed}.json", answers)
        if (index+1) % 8 == 0:
            print(index+1, "pairs", flush=True)


def summary(rows):
    require([r["view"]["seed"] for r in rows] == list(SEEDS), "Missing, duplicate or reordered cases")
    for row in rows:
        seed = row["view"]["seed"]
        require(row["task"] == case(seed) and row["model"] == MODEL and row["revision"] == REVISION,
                "Changed task or checkpoint")
        for item in row["runs"].values():
            require(0 < item["generation"]["output_tokens"] <= BUDGET, "Unexpected budget")
    for key, other in zip(CARDS, reversed(CARDS)):
        for group in ("all", "wrapper", "omission", "zh", "en"):
            subset = [r for r in rows if group in ("all", r["task"]["fault"], r["task"]["language"])]
            results = [r["runs"][key] for r in subset]
            yield dict(card=key, subset=group, n=len(subset),
                       valid=sum(r["check"]["status"] == "valid" for r in results),
                       exact=sum(r["exact"] for r in results), passed=sum(r["passed"] for r in results),
                       unique_pass=sum(r["runs"][key]["passed"] and not r["runs"][other]["passed"] for r in subset),
                       input_tokens=sum(r["generation"]["input_tokens"] for r in results),
                       output_tokens=sum(r["generation"]["output_tokens"] for r in results))


def measure(args):
    path = args.root/"repair.jsonl.gz"
    if args.operation != "score":
        prior = list(read(path))
        if args.operation == "audit":
            return prior
        answers = [{k: r["runs"][k]["generation"] for k in CARDS} for r in prior]
        views = [r["view"] for r in prior]
    else:
        views = read_json(args.folder/"views.json")
        answers = [read_json(args.folder/f"{s}.json") for s in SEEDS]
    require(prepare() == views, "Changed preflight")
    specs = [case(s) for s in SEEDS]
    refs = [s["reference"] for s in specs]
    runs = {k: simulate(views, [a[k] for a in answers], refs, args.workers) for k in CARDS}
    rows = [dict(model=MODEL, revision=REVISION, view=view, task=spec, runs={k: runs[k][i]["result"] for k in CARDS})
            for i, (view, spec) in enumerate(zip(views, specs, strict=True))]
    if args.operation == "score":
        args.root.mkdir(parents=True, exist_ok=True)
        save_rows(path, rows)
    else:
        require(rows == prior, "Repair replay changed")
    return rows


if __name__ == "__main__":
    os.environ.setdefault("MUJOCO_GL", "egl")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation", choices=("prepare", "generate", "score", "audit", "replay"))
    p.add_argument("--folder", type=Path, default=Path("runs/repair"))
    p.add_argument("--root", type=Path, default=HERE)
    p.add_argument("--workers", type=int, default=1)
    p.add_argument("--model", type=Path)
    options = p.parse_args()
    if options.operation == "prepare":
        options.folder.mkdir(parents=True, exist_ok=False)
        save(options.folder/"views.json", prepare())
    elif options.operation == "generate":
        generate(options)
    else:
        csv = table(list(summary(measure(options))))
        output = options.root/"repair.csv"
        if options.operation == "score":
            with output.open("x") as stream:
                stream.write(csv)
        else:
            require(output.read_text() == csv, "Repair CSV changed")
        print(csv)
