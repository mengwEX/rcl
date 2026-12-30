"""Frozen XPolicyLab workcell comparison. No benchmark task or layout data."""

import argparse
import gzip
import json
import os
import random
import sys
from pathlib import Path
from unittest.mock import patch

from integrations.robodojo.bridge import Recorder, pair
from rcl.compact import COMPACT
from rcl.session import Session

from .assets import DEFAULT, ROOT
from .report import HERE, read, require, table
from .review import DIRECTIONS, ZH
from .workcell import Bench

SEEDS = range(2000, 2096)
TYPES = ("single", "then", "simultaneous", "two_arms")
CARDS = ("bare", "qualified", "independent")
BARE = Path(__file__).with_name("bare-card.txt").read_text().rstrip()
BLIND = """Translate the instruction into compact/0.4. Output only code.
Use left.tool or right.tool with move_mm, and left.gripper or right.gripper with curl_pct.
Movement directions are up, down, forward, back, left and right. Use positive distances in mm.
Closure is the absolute percentage closed. Write only bare numbers.
Individual syntax examples: left.tool.move_mm(forward,25) and right.gripper.curl_pct(50).
For sequential actions write separate lines. For simultaneous actions write one parallel(...)
with comma-separated full calls. Keep the requested side, order, grouping and values."""
# Independently specify displacement in WORLD millimetres for body yaw +90 degrees.
VECTORS = ((0, 0, 1), (0, 0, -1), (0, 1, 0), (0, -1, 0), (-1, 0, 0), (1, 0, 0))


def case(seed):
    index = seed-SEEDS.start
    direction, side, zh, mode = index//16, index//8 % 2, index//4 % 2, index % 4
    rng = random.Random(seed)
    mm, second = rng.sample((30, 35, 40, 45, 50, 55), 2)
    pct = rng.choice((15, 25, 35, 65, 75, 85))
    hands = ("left", "right")
    names = ("左", "右")
    name, other = hands[side], hands[1-side]
    movement = f"{name}.tool.move_mm({DIRECTIONS[direction]},{mm})"
    curl = f"{name}.gripper.curl_pct({pct})"
    extra = f"{other}.tool.move_mm({DIRECTIONS[direction ^ 1]},{second})"
    codes = (movement, f"{movement}.{curl}", f"parallel({movement},{curl})",
             f"parallel({movement},{extra})")
    goals = {name: [*(v*mm for v in VECTORS[direction]), pct if mode in (1, 2) else 50]}
    if mode == 3:
        goals[other] = [*(v*second for v in VECTORS[direction ^ 1]), 50]
    if zh:
        move = f"将{names[side]}侧工具向{ZH[direction]}移动 {mm} 毫米"
        grip = f"将{names[side]}侧夹爪闭合到 {pct}%"
        move2 = f"将{names[1-side]}侧工具向{ZH[direction ^ 1]}移动 {second} 毫米"
        texts = (f"{move}。", f"先{move}，完成后再{grip}。", f"{move}，同时{grip}。",
                 f"同时完成两个动作，{move}，{move2}。")
    else:
        move = f"move the {name} tool {DIRECTIONS[direction]} by {mm} mm"
        grip = f"set the {name} gripper to {pct}% closed"
        move2 = f"move the {other} tool {DIRECTIONS[direction ^ 1]} by {second} mm"
        texts = (f"Please {move}.", f"First {move}, then {grip}.",
                 f"At the same time, {move} and {grip}.", f"Simultaneously {move} and {move2}.")
    return texts[mode], goals, codes[mode]


def condition(chat, name):
    if name == "qualified":
        return chat
    user = chat[1]["content"]
    view = json.loads(user[-1]["text"])
    if name == "bare":
        view["calls_default_ms"] = {k.split("(")[0]: t for k, t in view["calls_default_ms"].items()}
        fields = user[:-1]+[dict(type="text", text=json.dumps(view, ensure_ascii=False, separators=(",", ":")))]
        role = BARE
    elif name == "independent":
        fields = [dict(type="text", text=view["instruction"])]
        role = BLIND
    else:
        raise ValueError(name)
    return [dict(role="system", content=[dict(type="text", text=role)]), dict(role="user", content=fields)]


class Prompt:
    def __init__(self, operator, card):
        self.operator, self.card = operator, card

    def generate(self, chat):
        return self.operator.generate(condition(chat, self.card))


def judge(rows):
    from XPolicyLab.policy.RUA.agent import capabilities, check_steps, preflight

    class Checker(Session):
        def _preflight(self, program, planned_ms):
            check_steps(program["steps"], self._tree)

    host = Checker()
    baseline, candidate, check = (rows[k] for k in CARDS)
    for item in (candidate, check):
        for k in ("case", "instruction", "initial", "reference", "expected_mm_pct"):
            require(item[k] == baseline[k], "Unpaired "+k)
        require(item["frames"][0] == baseline["frames"][0], "Changed initial RGB")
    host._bind(capabilities(baseline["initial"]))
    results = {}
    for name in ("bare", "qualified"):
        source = rows[name]["generation"]["raw"]
        reply = host.compare(host.observe()["snapshot"], source, check["generation"]["raw"], syntax=COMPACT)
        if reply["status"] == "match":
            require(preflight(source, host.observe())[0] == rows[name]["canonical"], "Different preflight")
        results[name] = reply
    return results


def score(rows):
    for name in CARDS:
        for family in ("all", *TYPES):
            selected = [r for r in rows if family in ("all", r["family"])]
            current = [r["runs"][name] for r in selected]
            results = dict(card=name, family=family, n=len(current),
                           valid=sum(bool(r["canonical"]) for r in current),
                           exact=sum(r["difference"] is None for r in current),
                           endpoints=sum(r["passed"] for r in current), task_pass=sum(r["task_pass"] for r in current),
                           input_tokens=sum(r["generation"]["input_tokens"] for r in current),
                           output_tokens=sum(r["generation"]["output_tokens"] for r in current))
            if name != "independent":
                allow = [r["agreement"][name]["status"] == "match" for r in selected]
                correct = [r["difference"] is None for r in current]
                results.update(matches=sum(allow),
                               wrong_accepts=sum(a and not c for a, c in zip(allow, correct)),
                               blocked_correct=sum(not a and c for a, c in zip(allow, correct)))
            else:
                results.update(matches="", wrong_accepts="", blocked_correct="")
            yield results


def run(args):
    from XPolicyLab.policy.RUA import model as policy
    from XPolicyLab.policy.RUA.vision import MODEL, REVISION, Generation

    cases = [case(s) for s in SEEDS]
    cfg = dict(env_cfg_type="arx_x5", action_type="ee", bench_name="RoboDojo", ckpt_name="qwen3vl", seed="0")
    file = args.root/"addressing.jsonl.gz"
    if args.replay:
        old = list(read(file))
        require([r["seed"] for r in old] == list(SEEDS), "Missing episode")
        with patch.object(policy, "Operator"):
            model = policy.Model(dict(cfg, model_path=str(args.root.resolve())))
    else:
        args.root.mkdir(exist_ok=True, parents=True)
        if file.exists() or (args.root/"addressing.csv").exists():
            raise FileExistsError(file)
        if args.model:
            cfg["model_path"] = str(args.model.resolve())
        model = policy.Model(cfg)
        operator = model.operator
    benches = {idx: Bench(args.assets, args.assets) for idx in (2, 5)}
    rows = []
    try:
        for i in range(0, len(cases), 2):
            outputs = {}
            shift = (i//2) % len(CARDS)
            for name in CARDS[shift:]+CARDS[:shift]:
                if args.replay:
                    with patch.object(policy, "Operator") as fake:
                        fake.generate.side_effect = [Generation(**old[j]["runs"][name]["generation"])
                                                     for j in (i+1, i)]
                        model.operator = Recorder(fake)
                else:
                    model.operator = Recorder(Prompt(operator, name))
                outputs[name] = pair(model, benches, i, cases)
            for j in range(2):
                k = i+j
                runs = {name: outputs[name][j] for name in CARDS}
                row = dict(seed=SEEDS[k], family=TYPES[k % 4], model=MODEL, revision=REVISION,
                           runs=runs, agreement=judge(runs))
                if args.replay:
                    require(old[k] == row, f"Replay changed for {SEEDS[k]}")
                rows.append(row)
            print(i+2, "triples complete", flush=True)
    finally:
        for b in benches.values():
            b.close()
    data = table(list(score(rows)))
    if args.replay:
        require(data == (args.root/"addressing.csv").read_text(), "Summary changed")
    else:
        with gzip.GzipFile(filename=str(file), mode="xb", mtime=0) as stream:
            for row in rows:
                stream.write((json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":"))+"\n").encode())
        with (args.root/"addressing.csv").open("x") as stream:
            stream.write(data)
    print(data)


if __name__ == "__main__":
    os.environ.setdefault("MUJOCO_GL", "egl")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dojo", type=Path, default=ROOT/".external/RoboDojo")
    p.add_argument("--assets", type=Path, default=DEFAULT)
    p.add_argument("--model", type=Path)
    p.add_argument("--root", type=Path, default=HERE)
    p.add_argument("--replay", action="store_true")
    args = p.parse_args()
    sys.path.insert(0, str(args.dojo.resolve()))
    run(args)
