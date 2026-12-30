"""Can an independent transcription catch errors that KEEP-or-edit missed?"""

import argparse
import gzip
import json
import os
import random
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path

from rcl.compact import COMPACT

from .operator import MODEL, REVISION, Operator
from .report import HERE, read, require, table
from .review import DIRECTIONS, REVIEW, ZH, evaluate

SEEDS = range(1600, 1792)
FAULTS = ("direction", "finger", "distance", "closure")
INDEPENDENT = """Translate the original instruction into a complete compact/0.4 robot program.
Output only the program. Keep actions in the stated order. No header, explanation or Markdown.
Only supply a time if the instruction specifies one. Times are whole milliseconds with suffix ms.
Example calls showing syntax for individual actions only:
body.stand(1000ms)
left.hand.move_mm(right,20)
right.hand.middle.curl_pct(10)
Chain calls with a dot or newline. Hand is left or right. Finger is index or middle.
Directions are up, down, forward, back, left, right (relative to the robot).
move_mm uses a positive distance in millimetres. curl_pct uses an absolute percentage."""


def scenario(seed):
    i = seed-SEEDS.start
    direction = i//32
    zh, alt = (i//16) % 2, (i//8) % 2
    kind = "clean" if i % 8 < 4 else FAULTS[i % 4]
    rng = random.Random(seed)
    side, finger = rng.randrange(2), rng.randrange(2)
    hand = ("left", "right")[side]
    fingers = ("index", "middle")
    distance, percent = rng.choice((40, 50, 60, 70)), rng.choice((20, 35, 50, 65))
    d = DIRECTIONS[direction]
    goal = dict(direction=d, side=hand, finger=fingers[finger], mm=distance, percent=percent)
    if zh:
        h, f = ("左手", "右手")[side], ("食指", "中指")[finger]
        if alt:
            text = (f"站稳 2 秒。把{h}往{ZH[direction]}移 {distance} 毫米。"
                    f"做完后把同一只手的{f}弯到 {percent}%。")
        else:
            text = (f"先站稳 2 秒，再把{h}向{ZH[direction]}移动 {distance} 毫米，"
                    f"最后把{h}{f}弯曲到 {percent}%。")
    elif alt:
        text = (f"Stabilize for 2 seconds. Shift your {hand} hand {distance} mm {d}. "
                f"After that, curl the {fingers[finger]} finger on that same hand to {percent}%.")
    else:
        text = (f"Stand steadily for 2 seconds. Then move the {hand} hand {d} by {distance} mm. "
                f"Finally curl the {hand} {fingers[finger]} finger to {percent}%.")
    if kind == "direction":
        d = DIRECTIONS[direction ^ 1]
    elif kind == "finger":
        finger ^= 1
    elif kind == "distance":
        distance += 20
    elif kind == "closure":
        percent += 25
    draft = (f"body.stand(2000ms).{hand}.hand.move_mm({d},{distance})"
             f".{hand}.hand.{fingers[finger]}.curl_pct({percent})")
    return dict(instruction=text, draft=draft, fault=kind, goal=goal, language="zh" if zh else "en", alt=bool(alt))


def public(sim, data):
    snap = sim.observe()["snapshot"]
    check = sim.check(snap, data["draft"], syntax=COMPACT)
    require(check["status"] == "valid", "Draft is invalid")
    return dict(instruction=data["instruction"], draft=data["draft"], check=check)


def prepare(folder):
    from rcl.sim import Humanoid
    folder.mkdir(exist_ok=True, parents=True)
    with Humanoid("stand", "h1hand", SEEDS.start) as sim:
        for seed in SEEDS:
            sim.reset(seed)
            with (folder/f"{seed}.json").open("x") as stream:
                json.dump(public(sim, scenario(seed)), stream, ensure_ascii=False)


def prompts(view):
    return {"plain": (REVIEW, json.dumps(view, separators=(",", ":"), ensure_ascii=False)),
            "independent": (INDEPENDENT, view["instruction"])}


def generate(folder, path):
    model = Operator(path)
    for seed in SEEDS:
        view = json.loads((folder/f"{seed}.json").read_text())
        out = folder/f"{seed}.response.json"
        if out.exists():
            raise FileExistsError(out)
        answers = {}
        options = list(prompts(view).items())
        if seed % 2:
            options.reverse()
        for name, (role, msg) in options:
            chat = [{"role": "system", "content": [{"type": "text", "text": role}]},
                    {"role": "user", "content": [{"type": "text", "text": msg}]}]
            answers[name] = asdict(model.generate(chat))
        with out.open("x") as stream:
            json.dump(answers, stream)
        print(seed, "complete", flush=True)


def trial(sim, seed, inputs, answers):
    data = scenario(seed)
    sim.reset(seed)
    require(public(sim, data) == inputs, f"Draft changed on {seed}")
    comparison = sim.compare(sim.observe()["snapshot"], data["draft"], answers["independent"]["raw"], syntax=COMPACT)
    runs = {name: evaluate(sim, seed, name, answers[name], scenario=data, allow_keep=name == "plain")
            for name in ("plain", "independent")}
    for result in runs.values():
        for key in ("before", "after"):
            result["receipt"].pop(key)
    return dict(seed=seed, model=MODEL, revision=REVISION, task=data, view=inputs, runs=runs, comparison=comparison)


def chunk(args):
    from rcl.sim import Humanoid
    batch, folder, previous = args
    rows = []
    with Humanoid("stand", "h1hand", batch[0]) as sim:
        for seed in batch:
            if previous:
                old = previous[seed]
                view = old["view"]
                answers = {k: v["generation"] for k, v in old["runs"].items()}
            else:
                view = json.loads((folder/f"{seed}.json").read_text())
                answers = json.loads((folder/f"{seed}.response.json").read_text())
            row = trial(sim, seed, view, answers)
            if previous:
                require(row == old, f"Replay mismatch on {seed}")
            rows.append(row)
    print(batch[0], "to", batch[-1], "complete", flush=True)
    return rows


def summary(rows):
    for name in ("plain", "independent"):
        for fault in ("all", "clean", *FAULTS):
            cases = [r for r in rows if fault in ("all", r["task"]["fault"])]
            runs = [r["runs"][name] for r in cases]
            allow = ([v["kept"] for v in runs] if name == "plain" else
                     [r["comparison"]["status"] == "match" for r in cases])
            yield dict(method=name, fault=fault, trials=len(runs), accepts=sum(allow),
                       wrong_accepts=sum(a and r["task"]["fault"] != "clean" for a, r in zip(allow, cases)),
                       blocked_clean=sum(not a and r["task"]["fault"] == "clean" for a, r in zip(allow, cases)),
                       preflight_ok=sum(v["check"]["status"] == "valid" for v in runs),
                       intent_matches=sum(v["aligned"] for v in runs),
                       motion_ok=sum(v["receipt"]["status"] == "succeeded" for v in runs),
                       task_pass=sum(v["passed"] for v in runs),
                       input_tokens=sum(v["generation"]["input_tokens"] for v in runs),
                       output_tokens=sum(v["generation"]["output_tokens"] for v in runs))


def score(folder, root, workers, replay):
    path = root/"agreement.jsonl.gz"
    previous = list(read(path)) if replay else []
    if replay:
        require([r["seed"] for r in previous] == list(SEEDS), "Missing rows")
    prior = {r["seed"]: r for r in previous}
    batches = [list(SEEDS[i:i+12]) for i in range(0, len(SEEDS), 12)]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        args = [(b, folder, {s: prior[s] for s in b} if replay else {}) for b in batches]
        rows = [r for group in pool.map(chunk, args) for r in group]
    stats = table(list(summary(rows)))
    if replay:
        require(stats == (root/"agreement.csv").read_text(), "Summary mismatch")
    else:
        root.mkdir(exist_ok=True, parents=True)
        with gzip.GzipFile(filename=str(path), mode="xb", mtime=0) as f:
            for row in rows:
                f.write((json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":"))+"\n").encode())
        with (root/"agreement.csv").open("x") as stream:
            stream.write(stats)
    print(stats)


if __name__ == "__main__":
    os.environ.setdefault("MUJOCO_GL", "egl")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation", choices=("prepare", "generate", "score", "replay"))
    p.add_argument("--root", type=Path, default=HERE)
    p.add_argument("--model", type=Path)
    p.add_argument("--folder", type=Path, default=Path("runs/agreement"))
    p.add_argument("--workers", type=int, default=1)
    args = p.parse_args()
    if args.operation == "prepare":
        prepare(args.folder)
    elif args.operation == "generate":
        generate(args.folder, args.model)
    else:
        score(args.folder, args.root, args.workers, args.operation == "replay")
