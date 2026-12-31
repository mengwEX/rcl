"""Give RUA a different instruction during motion on a free-space MuJoCo X5."""

import argparse
import hashlib
import json
import math
import os
import sys
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import numpy as np

from integrations.rua.assets import DEFAULT, ROOT
from integrations.rua.report import require
from integrations.rua.workcell import Bench
from rcl import RCLError, compile_rcl, dual
from rcl.pose import angle
from rcl.preview import first_difference

from .interrupt import digest
from .policy.RUA import agent
from .policy.RUA.vision import MODEL, REVISION, Generation

TAIL = 20
FOLLOWUPS = ("wait", "reverse", "switch")
STARTS = (
    (
        (1, 8),
        "Raise the left tool 70 mm, then set the left gripper to 70% closed.",
        "left.tool.move_mm(up,70).left.gripper.curl_pct(70)",
        ("Lower the left tool 35 mm.", "left.tool.move_mm(down,35)"),
        ("Raise the right tool 45 mm.", "right.tool.move_mm(up,45)"),
    ),
    (
        (3, 14),
        "先把右侧工具向前移动 60 毫米，然后把右侧夹爪闭合到 65%。",
        "right.tool.move_mm(forward,60).right.gripper.curl_pct(65)",
        ("将右侧工具后移 35 毫米。", "right.tool.move_mm(back,35)"),
        ("将左侧工具向前移动 40 毫米。", "left.tool.move_mm(forward,40)"),
    ),
    (
        (5, 16),
        "Move the left tool 55 mm to the right, then set its gripper to 75% closed.",
        "left.tool.move_mm(right,55).left.gripper.curl_pct(75)",
        ("Move the left tool 35 mm to the left.", "left.tool.move_mm(left,35)"),
        ("Move the right tool back 45 mm.", "right.tool.move_mm(back,45)"),
    ),
    (
        (7, 20),
        "先将右侧工具下移 55 毫米，再把右侧夹爪闭合到 80%。",
        "right.tool.move_mm(down,55).right.gripper.curl_pct(80)",
        ("将右侧工具抬高 35 毫米。", "right.tool.move_mm(up,35)"),
        ("将左侧工具向右移动 40 毫米。", "left.tool.move_mm(right,40)"),
    ),
)


def cases():
    for i, (cuts, first, source, reverse, switch) in enumerate(STARTS):
        zh = not first.isascii()
        new = (
            "取消原计划。从当前位置开始，只做下面这一步。"
            if zh
            else ("Cancel the previous plan. From here, do only the following step. ")
        )
        wait = ("保持不动 800 毫秒。" if zh else "Hold still for 800 ms.", "wait_ms(800)")
        for cut in cuts:
            for kind, (text, goal) in zip(FOLLOWUPS, (wait, reverse, switch), strict=True):
                yield {
                    "start": i,
                    "cut": cut,
                    "change": kind,
                    "instructions": [first, new + text],
                    "expected": [source, goal],
                }


def fingerprint(chat):
    def encode(obj):
        from PIL import Image

        if not isinstance(obj, Image.Image):
            raise TypeError(type(obj))
        return {"mode": obj.mode, "size": obj.size, "pixels": hashlib.sha256(obj.tobytes()).hexdigest()}

    packet = json.dumps(chat, default=encode, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(packet.encode()).hexdigest()


class Workcell:
    """Offer the live reading, raw head RGB and current text on every simulator tick."""

    def __init__(self, bench, info, cut, instructions):
        self.bench, self.robot_action_dim_info, self.action_type = bench, info, "ee"
        self.cut, self.instructions, self.steps = cut, instructions, []
        bench.reset({}, {})

    def is_episode_end(self):
        return len(self.steps) == self.cut + TAIL

    def read(self):
        return agent.as_array(self.bench.driver.state())

    def get_obs(self):
        from XPolicyLab.utils.process_data import unpack_robot_state

        text = self.instructions[int(len(self.steps) >= self.cut)]
        return {
            "state": unpack_robot_state(self.read(), "ee", self.robot_action_dim_info),
            "vision": {"cam_head": {"color": np.asarray(self.bench.rgb())}},
            "extra_info": {"detailed_instruction": text},
        }

    def take_action(self, action):
        from XPolicyLab.utils.process_data import pack_robot_state

        rows = pack_robot_state({"state": action}, "ee", self.robot_action_dim_info).reshape(2, 8)
        b = self.bench
        before = self.read()
        b.rig.advance(b.robot.controls(b.rig.joints(), rows))
        self.steps.append((before, rows.ravel(), self.read()))


class Recorder:
    def __init__(self, operator, clock, archive=None):
        self.operator, self.clock, self.archive = operator, clock, archive
        self.calls = []

    def generate(self, messages):
        tick, request = self.clock(), fingerprint(messages)
        if self.archive is None:
            result = self.operator.generate(messages)
        else:
            old = self.archive[len(self.calls)]
            require((tick, request) == (old["tick"], old["request_sha256"]), "Different request")
            result = Generation(**old["reply"])
        require(
            isinstance(result.raw, str)
            and 0 < result.seconds < math.inf
            and all(type(n) is int and n > 0 for n in (result.input_tokens, result.output_tokens)),
            "Invalid generation record",
        )
        self.calls.append({"tick": tick, "request_sha256": request, "reply": asdict(result)})
        return result


class Client:
    def __init__(self, model):
        self.model = model

    def call(self, func_name, obs=None):
        method = getattr(self.model, func_name)
        return method() if obs is None else method(obs)


def grade(steps, source, calls, tick):
    tree = agent.capabilities(agent.state_from_rows(steps[0][0].reshape(2, 8)))
    expected, _ = agent.preflight(source, tree)
    samples = dual.plan(expected, tree)
    require(len(samples) >= len(steps), "Short reference")
    difference = {"fields": ["missing_request"]}
    if calls and calls[0]["tick"] == tick:
        try:
            actual, _ = agent.preflight(calls[0]["reply"]["raw"], tree)
            difference = first_difference(compile_rcl(actual), compile_rcl(expected))
        except RCLError as error:
            difference = {"rejected": error.detail}
    wrong, mm, rad, pp = [], 0.0, 0.0, 0.0
    for i, (_, command, observed) in enumerate(steps):
        reference = samples[i]
        if not np.allclose(command, agent.as_array(reference), atol=1e-6, rtol=0):
            wrong.append(tick + i)
        state = agent.state_from_rows(observed.reshape(2, 8))
        for side in dual.SIDES:
            a, b = state[side], reference[side]
            mm = max(mm, 1000 * math.dist(a["position_m"], b["position_m"]))
            pp = max(pp, 100 * abs(a["fraction"] - b["fraction"]))
            rad = max(rad, angle(a["orientation_xyzw"], b["orientation_xyzw"]))
    checks = {
        "single_call": len(calls) == 1 and calls[0]["tick"] == tick,
        "program": difference is None,
        "references": not wrong,
        "tracking": mm <= 15 and pp <= 8 and rad <= 0.1,
    }
    return {
        "checks": checks,
        "passed": all(checks.values()),
        "difference": difference,
        "wrong_ticks": wrong,
        "peak_mm": round(mm, 6),
        "peak_rad": round(rad, 7),
        "peak_pp": round(pp, 6),
        "trace_sha256": digest(steps),
    }


def evaluate(model, bench, case, old=None):
    from .policy.RUA import deploy

    cut = case["cut"]
    cell = Workcell(bench, model.info, cut, case["instructions"])
    logger = Recorder(model.operator, lambda: len(cell.steps), old["calls"] if old else None)
    with patch.object(model, "operator", logger):
        deploy.eval_one_episode(cell, Client(model))
    require(len(cell.steps) == cut + TAIL, "Wrong duration")
    phases = []
    for j, (start, end) in enumerate(((0, cut), (cut, cut + TAIL))):
        calls = [c for c in logger.calls if start <= c["tick"] < end]
        phases.append(grade(cell.steps[start:end], case["expected"][j], calls, start))
    return dict(case, calls=logger.calls, phases=phases, passed=all(p["passed"] for p in phases))


def matched(group):
    def prefix(row):
        return (
            [
                (c["tick"], c["request_sha256"], c["reply"]["raw"])
                for c in row["calls"]
                if c["tick"] < row["cut"]
            ],
            row["phases"][0]["trace_sha256"],
        )

    return all(prefix(r) == prefix(group[0]) for r in group[1:])


def load_policy(assets, model_path, archive):
    from .policy.RUA import model as policy
    from .policy.RUA.download_checkpoint import verify

    cfg = {"env_cfg_type": "arx_x5", "action_type": "ee", "model_path": str((model_path or assets).resolve())}
    if archive is None:
        verify(model_path)
        model = policy.Model(cfg)
        device = model.operator.device
    else:
        with patch.object(policy, "Operator"):
            model = policy.Model(cfg)
        device = archive["device"]
        require(device in ("cpu", "cuda"), "Unrecognized device")
    return model, device


def run(assets, model_path, archive=None):
    model, device = load_policy(assets, model_path, archive)
    rows = []
    bench = Bench(assets, assets)
    try:
        for i, case in enumerate(cases()):
            row = evaluate(model, bench, case, archive["cases"][i] if archive else None)
            rows.append(row)
            print(
                i + 1,
                case["change"],
                case["cut"],
                row["passed"],
                [c["reply"]["raw"] for c in row["calls"]],
                flush=True,
            )
    finally:
        bench.close()
    trios = [matched(rows[i : i + 3]) for i in range(0, len(rows), 3)]
    return {
        "model": MODEL,
        "revision": REVISION,
        "device": device,
        "tick_ms": agent.TICK,
        "tail": TAIL,
        "matched_prefixes": trios,
        "passed": sum(r["passed"] for r in rows),
        "cases": rows,
    }


def experiment(name, description, collect):
    os.environ.setdefault("MUJOCO_GL", "egl")
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--dojo", type=Path, default=ROOT / ".external/RoboDojo")
    parser.add_argument("--assets", type=Path, default=DEFAULT)
    parser.add_argument("--out", type=Path, default=ROOT / "results/robodojo" / (name + ".json"))
    input_mode = parser.add_mutually_exclusive_group(required=True)
    input_mode.add_argument("--model", type=Path)
    input_mode.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(args.dojo.resolve()))
    if not args.replay and args.out.exists():
        raise FileExistsError(args.out)
    old = json.loads(args.out.read_text()) if args.replay else None
    if args.replay:
        require(isinstance(old, dict) and old, "Missing replay")
    result = collect(args.assets, args.model, old)
    if args.replay:
        require(json.dumps(result, sort_keys=True) == json.dumps(old, sort_keys=True), "Archive changed")
    else:
        with args.out.open("x") as f:
            json.dump(result, f, ensure_ascii=False, allow_nan=False, indent=2)
            f.write("\n")
    return result


def main():
    result = experiment("revise", __doc__, run)
    print("Matched prefixes", sum(result["matched_prefixes"]), "of", len(result["matched_prefixes"]))
    for name in FOLLOWUPS:
        rows = [r for r in result["cases"] if r["change"] == name]
        print(name, sum(r["passed"] for r in rows), "of", len(rows))


if __name__ == "__main__":
    main()
