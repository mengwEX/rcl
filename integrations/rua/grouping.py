"""Compare two explicit notations for simultaneity in new humanoid gestures."""

import argparse
import gzip
import hashlib
import json
import os
import random
import re
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path

from rcl import RCLError, compile_rcl
from rcl.compact import _Compact, catalog, expand
from rcl.language import MAX_WIDTH, TOKEN, check_source
from rcl.preview import first_difference

from .gestures import prepare
from .operator import MODEL, REVISION, Operator
from .report import HERE, read, require, table
from .review import DIRECTIONS, ZH

SEEDS = range(2200, 2320)
KINDS = ("hands", "fingers", "cross", "three", "follow")
CARDS = ("prefix", "infix")
SYSTEM = """Write a robot program for the humanoid in the photograph. Output only executable calls.
Use exactly the requested actions, directions, quantities and order, once each. Use complete part paths.
Available directions: up, down, forward, back, left, right. Positive distances use bare millimetres.
Closure is an absolute percentage. Use bare numbers. An explicit duration ends in ms. Use default
durations unless requested. Individual syntax examples:
body.stand(1000ms)
right.hand.move_mm(up,40)
left.hand.index.curl_pct(30)
Each newline or dot between complete calls means AFTER completion.
For simultaneous actions on independent parts use a single line with {rule}. Example:
{example}
Keep other actions on separate lines. Never include a header, code fence or explanation."""
FORMAT = {"prefix": ("parallel(...)", "parallel(left.hand.move_mm(up,30),right.hand.move_mm(down,40))"),
          "infix": ("& between calls", "left.hand.move_mm(up,30) & right.hand.move_mm(down,40)")}


class Infix(_Compact):
    """Experiment only. A group of 2–4 whole calls joined by same-line ampersands."""
    lexer = re.compile(TOKEN.pattern+r"|&")

    def group(self):
        if self.token == "wait_ms":
            return super().group()
        calls = [self.command()]
        while self.token == "&":
            if len(calls) == MAX_WIDTH:
                self.fail("Too many parallel actions", "BUDGET")
            if re.search(r"[\r\n]", self.source[self.previous_end:self.start]):
                self.fail("A parallel separator cannot begin the next line")
            self.take("&")
            if re.search(r"[\r\n]", self.source[self.previous_end:self.start]):
                self.fail("A parallel separator cannot end a line")
            calls.append(self.command())
        self.count += len(calls)
        return "parallel("+",".join(calls)+")" if len(calls) > 1 else calls[0]


def task(seed):
    i = seed-SEEDS.start
    direction, kind, zh, together = i//20, KINDS[(i//4) % 5], i//2 % 2, i % 2
    # The serial and simultaneous versions use the same actions and values.
    rng = random.Random(seed-together)
    first = rng.randrange(2)
    second = 1-first
    names = ("left", "right")
    labels = ("左手", "右手")
    digits = ("index", "middle", "ring")
    fingers = ("食指", "中指", "无名指")
    mm = rng.sample((35, 45, 55, 65), 2)
    pct = rng.sample((25, 35, 45, 60, 70, 80), 3)

    def move(side, d, length):
        description = (f"把{labels[side]}向{ZH[d]}移动 {length} 毫米" if zh else
                       f"move the {names[side]} hand {DIRECTIONS[d]} by {length} mm")
        return description, f"{names[side]}.hand.move_mm({DIRECTIONS[d]},{length})"

    def curl(side, digit, value):
        description = (f"把{labels[side]}{fingers[digit]}弯曲到 {value}%" if zh else
                       f"curl the {names[side]} {digits[digit]} finger to {value}%")
        return description, f"{names[side]}.hand.{digits[digit]}.curl_pct({value})"

    actions = {
        "hands": [move(first, direction, mm[0]), move(second, direction ^ 1, mm[1])],
        "fingers": [curl(first, 0, pct[0]), curl(first, 1, pct[1])],
        "cross": [move(first, direction, mm[0]), curl(second, 0, pct[0])],
        "three": [curl(first, 0, pct[0]), curl(second, 1, pct[1]), curl(second, 2, pct[2])],
        "follow": [move(first, direction, mm[0]), move(second, direction ^ 1, mm[1])],
    }[kind]
    words, calls = zip(*actions)
    if zh:
        lead = "先站稳 2 秒。接下来" + ("同时" if together else "按顺序逐个") + "完成以下动作，"
        text = lead + "，".join(words) + "。"
    else:
        lead = "Stand steadily for 2 seconds. Next, perform the following actions "
        text = lead + ("simultaneously" if together else "one after another, in order") + ". "
        text += ", ".join(words).capitalize()+"."
    code = "body.stand(2000ms)." + ("parallel("+",".join(calls)+")" if together else ".".join(calls))
    if kind == "follow":
        note, call = curl(first, 1, pct[1])
        text += ("上述动作全部结束后，" if zh else " After all of those finish, ")+note+("。" if zh else ".")
        code += "."+call
    return dict(text=text, source=code, kind=kind, language="zh" if zh else "en",
                timing="together" if together else "serial")


def generate(folder, model):
    from PIL import Image
    operator = Operator(model)
    for seed in SEEDS:
        dst = folder/f"{seed}.response.json"
        if dst.exists():
            raise FileExistsError(dst)
        inputs = json.loads((folder/f"{seed}.json").read_text())
        image = Image.open(folder/f"{seed}.png").convert("RGB")
        require(hashlib.sha256(image.tobytes()).hexdigest() == inputs["rgb"], "Changed RGB")
        names = json.dumps(inputs["available"], separators=(",", ":"))
        text = f"Available calls and default durations (ms): {names}\nInstruction: "+inputs["instruction"]
        results = {}
        for style in (CARDS if (seed//2+seed) % 2 else reversed(CARDS)):
            rule, example = FORMAT[style]
            role = SYSTEM.format(rule=rule, example=example)
            question = [dict(role="system", content=[dict(type="text", text=role)]),
                        dict(role="user", content=[dict(type="image", image=image), dict(type="text", text=text)])]
            results[style] = asdict(operator.generate(question))
        with dst.open("x") as f:
            json.dump(results, f, ensure_ascii=False)
        print(seed, "complete", flush=True)


def execute(sim, seed, card, answer, reference=None):
    sim.reset(seed)
    tree = sim.observe()
    token = tree["snapshot"]
    expected = expand(task(seed)["source"] if reference is None else reference, tree)
    require(sim.check(token, expected)["status"] == "valid", "Invalid oracle")
    draft = answer["raw"]
    try:
        check_source(draft)
        canonical = expand(draft, tree) if card == "prefix" else Infix(draft, tree).program()
        check = sim.check(token, canonical)
    except RCLError as exc:
        check = dict(status="rejected", error=exc.detail)
    result = dict(generation=answer, check=check, exact=False, motion_ok=False, passed=False)
    if check["status"] != "valid":
        return result
    diff = first_difference(compile_rcl(canonical), compile_rcl(expected))
    reply = sim.run("gesture", token, canonical)
    for key in ("before", "after"):
        reply.pop(key)
    if reply["status"] == "succeeded":
        while sim.scene()["remaining_ms"]:
            ms = min(10000, sim.scene()["remaining_ms"])
            hold = sim.run("hold-"+str(sim.scene()["tick"]), sim.observe()["snapshot"],
                           f'rcl("humanoid/0.2").wait({ms}ms)')
            if hold["status"] != "succeeded":
                break
    episode = sim.episode.summary()
    motion = reply["status"] == "succeeded"
    return dict(result, canonical=canonical, receipt=reply, episode=episode, difference=diff,
                exact=diff is None, motion_ok=motion, passed=motion and diff is None and episode["passed"] is True)


def chunk(args):
    from rcl.sim import Humanoid
    seeds, folder, prior = args
    rows = []
    with Humanoid("stand", "h1hand", seeds[0]) as sim:
        for seed in seeds:
            if prior:
                old = prior[seed]
                inputs = old["view"]
                answers = {k: old["runs"][k]["generation"] for k in CARDS}
            else:
                inputs = json.loads((folder/f"{seed}.json").read_text())
                answers = json.loads((folder/f"{seed}.response.json").read_text())
            sim.reset(seed)
            available = {k: v["ms"] for k, v in catalog(sim.observe())["calls"].items()}
            require(inputs["instruction"] == task(seed)["text"] and available == inputs["available"], "Inputs changed")
            runs = {name: execute(sim, seed, name, answers[name]) for name in CARDS}
            row = dict(seed=seed, model=MODEL, revision=REVISION, task=task(seed), view=inputs, runs=runs)
            if prior:
                require(old == row, f"Replay changed at {seed}")
            rows.append(row)
    print("Finished", seeds[0], seeds[-1], flush=True)
    return rows


def summary(rows):
    for card in CARDS:
        for name in ("all", "serial", "together", *KINDS):
            group = [r for r in rows if name in ("all", r["task"]["timing"], r["task"]["kind"])]
            runs = [r["runs"][card] for r in group]
            yield dict(card=card, subset=name, n=len(group),
                       valid=sum(r["check"]["status"] == "valid" for r in runs),
                       exact=sum(r["exact"] for r in runs), motion_ok=sum(r["motion_ok"] for r in runs),
                       passed=sum(r["passed"] for r in runs),
                       unique_pass=sum(r["passed"] and not row["runs"][CARDS[1-CARDS.index(card)]]["passed"]
                                       for row, r in zip(group, runs)),
                       input_tokens=sum(r["generation"]["input_tokens"] for r in runs),
                       output_tokens=sum(r["generation"]["output_tokens"] for r in runs))


def score(folder, root, workers, replay):
    path = root/"grouping.jsonl.gz"
    prior = list(read(path)) if replay else []
    if replay:
        require([r["seed"] for r in prior] == list(SEEDS), "Missing episode")
    batches = [(list(SEEDS[i:i+10]), folder, {r["seed"]: r for r in prior[i:i+10]})
               for i in range(0, len(SEEDS), 10)]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        rows = [r for group in pool.map(chunk, batches) for r in group]
    data = table(list(summary(rows)))
    if replay:
        require(data == (root/"grouping.csv").read_text(), "Changed summary")
    else:
        root.mkdir(exist_ok=True, parents=True)
        with gzip.GzipFile(filename=str(path), mode="xb", mtime=0) as stream:
            for row in rows:
                stream.write((json.dumps(row, separators=(",", ":"), ensure_ascii=False, allow_nan=False)+"\n").encode())
        with (root/"grouping.csv").open("x") as stream:
            stream.write(data)
    print(data)


if __name__ == "__main__":
    os.environ.setdefault("MUJOCO_GL", "egl")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation", choices=("prepare", "generate", "score", "replay"))
    p.add_argument("--root", type=Path, default=HERE)
    p.add_argument("--model", type=Path)
    p.add_argument("--folder", type=Path, default=Path("runs/grouping"))
    p.add_argument("--workers", type=int, default=1)
    args = p.parse_args()
    if args.operation == "prepare":
        prepare(args.folder, SEEDS, task)
    elif args.operation == "generate":
        generate(args.folder, args.model)
    else:
        score(args.folder, args.root, args.workers, args.operation == "replay")
