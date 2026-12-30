"""Controlled study of a pre-dispatch review. Faults are synthetic and balanced."""

import argparse
import gzip
import json
import os
import random
from dataclasses import asdict
from pathlib import Path

from rcl import compile_rcl
from rcl.compact import COMPACT

from .gestures import matches
from .operator import REVISION, Operator
from .report import HERE, read, require, table

SEEDS = range(1400, 1448)
DIRECTIONS = ("up", "down", "forward", "back", "left", "right")
ZH = ("上", "下", "前", "后", "左", "右")
FAULTS = ("clean", "direction", "finger", "distance")
REVIEW = """You are reviewing an operator's proposed RCL program before any robot motion.
Validate the proposed effects against every part of the original instruction, including direction,
distance, body part and closure. The syntax check does not verify the user's intent.
If the draft is correct, output exactly KEEP. Otherwise output only a corrected complete compact
program. Keep unaffected actions unchanged. Never use Markdown or give an explanation.
Use compact/0.4. Call signatures are body.stand(duration_ms with ms suffix),
SIDE.hand.move_mm(direction,distance) and SIDE.hand.FINGER.curl_pct(percent).
Chain with a dot. Direction is one of up,down,forward,back,left,right.
Distances are bare millimetres. Closure is an absolute percentage. Use the draft's syntax."""


def task(seed):
    rng = random.Random(seed)
    index = seed-SEEDS.start
    direction = index//8
    zh = (index//4) % 2
    kind = FAULTS[index % 4]
    side = rng.choice(("left", "right"))
    digit = rng.randrange(2)
    fingers = ("index", "middle")
    distance = rng.choice([45, 55, 65, 75])
    percent = rng.choice([25, 40, 60, 75])
    motion = DIRECTIONS[direction]
    part = fingers[digit]
    if zh:
        hand = "左手" if side == "left" else "右手"
        name = ("食指", "中指")[digit]
        instruction = (f"先站稳 2 秒，再把{hand}向{ZH[direction]}移动 {distance} 毫米，"
                       f"最后把{hand}{name}弯曲到 {percent}%。")
    else:
        instruction = (f"Stand steadily for 2 seconds. Then move the {side} hand {motion} by {distance} mm. "
                       f"Finally curl the {side} {part} finger to {percent}%.")
    goal = dict(direction=motion, side=side, finger=part, mm=distance, percent=percent)
    if kind == "direction":
        motion = DIRECTIONS[direction ^ 1]
    if kind == "distance":
        distance += 25
    if kind == "finger":
        part = fingers[1-digit]
    draft = (f"body.stand(2000ms).{side}.hand.move_mm({motion},{distance})"
             f".{side}.hand.{part}.curl_pct({percent})")
    return dict(instruction=instruction, draft=draft, fault=kind, goal=goal)


def prepare(folder):
    from rcl.sim import Humanoid
    folder.mkdir(exist_ok=True, parents=True)
    with Humanoid("stand", "h1hand", SEEDS.start) as sim:
        for seed in SEEDS:
            sim.reset(seed)
            snap = sim.observe()["snapshot"]
            data = task(seed)
            check = sim.check(snap, data["draft"], syntax=COMPACT, preview=True)
            require(check["status"] == "valid", "Invalid draft")
            public = dict(instruction=data["instruction"], draft=data["draft"], check=check)
            (folder/f"{seed}.json").write_text(json.dumps(public, ensure_ascii=False))


def generate(folder, model):
    operator = Operator(model)
    for seed in SEEDS:
        out = folder/f"{seed}.response.json"
        if out.exists():
            raise FileExistsError(out)
        answers = {}
        for variant in (("plain", "preview") if seed % 2 else ("preview", "plain")):
            public = json.loads((folder/f"{seed}.json").read_text())
            if variant == "plain":
                del public["check"]["preview"]
            text = json.dumps(public, separators=(",", ":"), ensure_ascii=False)
            chat = [{"role": "system", "content": [{"type": "text", "text": REVIEW}]},
                    {"role": "user", "content": [{"type": "text", "text": text}]}]
            answers[variant] = asdict(operator.generate(chat))
        out.write_text(json.dumps(answers))
        print(seed, [len(v["raw"]) for v in answers.values()], flush=True)


def evaluate(sim, seed, variant, answer, *, scenario=None, allow_keep=True):
    sim.reset(seed)
    data = task(seed) if scenario is None else scenario
    keep = allow_keep and answer["raw"].strip() == "KEEP"
    source = data["draft"] if keep else answer["raw"]
    token = sim.observe()["snapshot"]
    check = sim.check(token, source, syntax=COMPACT)
    aligned = False
    if check["status"] == "valid":
        program = compile_rcl(check["canonical"])
        plan = [dict(step=k, action=a) for k, g in enumerate(program["steps"]) for a in g.get("do", [])]
        aligned = len(program["steps"]) == 3 and matches(data["goal"], plan)
    reply = sim.run("review", token, source, syntax=COMPACT)
    if reply["status"] == "succeeded":
        while sim.scene()["remaining_ms"]:
            duration = min(10000, sim.scene()["remaining_ms"])
            rest = sim.run(f"hold-{sim.scene()['tick']}", sim.observe()["snapshot"],
                           f'rcl("humanoid/0.2").wait({duration}ms)')
            if rest["status"] != "succeeded":
                break
    episode = sim.episode.summary()
    return dict(variant=variant, generation=answer, kept=keep, aligned=aligned, check=check,
                receipt=reply, episode=episode,
                passed=aligned and reply["status"] == "succeeded" and episode["passed"] is True)


def summarize(rows):
    for variant in ("plain", "preview"):
        for fault in ("all", *FAULTS):
            group = [row["review"][variant] for row in rows if fault in ("all", row["task"]["fault"])]
            yield dict(variant=variant, fault=fault, trials=len(group), kept=sum(v["kept"] for v in group),
                       preflight_ok=sum(v["check"]["status"] == "valid" for v in group),
                       intent_matches=sum(v["aligned"] for v in group),
                       motion_ok=sum(v["receipt"]["status"] == "succeeded" for v in group),
                       task_pass=sum(v["passed"] for v in group),
                       input_tokens=sum(v["generation"]["input_tokens"] for v in group),
                       output_tokens=sum(v["generation"]["output_tokens"] for v in group))


def score(folder, root, replay):
    from rcl.sim import Humanoid
    path = root/"review.jsonl.gz"
    prior = {row["seed"]: row for row in read(path)} if replay else {}
    rows = []
    with Humanoid("stand", "h1hand", SEEDS.start) as sim:
        for seed in SEEDS:
            old = prior.get(seed)
            answers = ({k: v["generation"] for k, v in old["review"].items()} if replay
                       else json.loads((folder/f"{seed}.response.json").read_text()))
            review = {k: evaluate(sim, seed, k, answers[k]) for k in ("plain", "preview")}
            sim.reset(seed)
            check = sim.check(sim.observe()["snapshot"], task(seed)["draft"], syntax=COMPACT, preview=True)
            row = dict(seed=seed, revision=REVISION, task=task(seed), draft_check=check, review=review)
            if replay:
                for item in (row, old):
                    for v in item["review"].values():
                        for key in ("before", "after"):
                            v["receipt"].pop(key)
                require(old == row, f"Review mismatch on {seed}")
            else:
                require(check == json.loads((folder/f"{seed}.json").read_text())["check"], "Changed draft")
            rows.append(row)
            if len(rows) % 8 == 0:
                print(len(rows), "pairs complete", flush=True)
    stats = table(list(summarize(rows)))
    if replay:
        require(stats == (root/"review.csv").read_text(), "Review summary mismatch")
        return
    root.mkdir(exist_ok=True, parents=True)
    with gzip.GzipFile(filename=str(path), mode="xb", mtime=0) as f:
        for row in rows:
            f.write((json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":"))+"\n").encode())
    with (root/"review.csv").open("x") as f:
        f.write(stats)
    print(stats)


if __name__ == "__main__":
    os.environ.setdefault("MUJOCO_GL", "egl")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation", choices=("prepare", "generate", "score", "replay"))
    p.add_argument("--root", type=Path, default=HERE)
    p.add_argument("--model", type=Path)
    p.add_argument("--folder", type=Path, default=Path("runs/review"))
    args = p.parse_args()
    if args.operation == "prepare":
        prepare(args.folder)
    elif args.operation == "generate":
        generate(args.folder, args.model)
    else:
        score(args.folder, args.root, args.operation == "replay")
