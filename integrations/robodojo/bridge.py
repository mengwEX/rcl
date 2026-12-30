"""Exercise the actual XPolicyLab RUA interface on an independent MuJoCo cell."""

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
from rcl import compile_rcl, dual
from rcl.compact import expand
from rcl.preview import first_difference

# The evaluator withholds the numeric goals. Cover body axes, both arms,
# non-contiguous active slots, sequential dispatch and simultaneous movement.
CASES = (
    ("Raise the left tool by 50 mm.", {"left": [0, 0, 50, 50]}, "left.tool.move_mm(up,50)"),
    ("将右侧工具向前移动 45 毫米。", {"right": [0, 45, 0, 50]}, "right.tool.move_mm(forward,45)"),
    ("Move the right tool 55 mm to the left.", {"right": [-55, 0, 0, 50]}, "right.tool.move_mm(left,55)"),
    ("把左侧夹爪闭合到 75%。", {"left": [0, 0, 0, 75]}, "left.gripper.curl_pct(75)"),
    ("Move the left tool 40 mm to the right and then set the left gripper to 30% closed.",
     {"left": [40, 0, 0, 30]}, "left.tool.move_mm(right,40).left.gripper.curl_pct(30)"),
    ("同时把左边的工具抬高 30 毫米，右边的工具降低 40 毫米。",
     {"left": [0, 0, 30, 50], "right": [0, 0, -40, 50]},
     "parallel(left.tool.move_mm(up,30),right.tool.move_mm(down,40))"),
    ("Set the left gripper to 20% closed and the right one to 80% closed at the same time.",
     {"left": [0, 0, 0, 20], "right": [0, 0, 0, 80]},
     "parallel(left.gripper.curl_pct(20),right.gripper.curl_pct(80))"),
    ("先把右边的工具后移 35 毫米，然后把右侧夹爪闭合到 65%。", {"right": [0, -35, 0, 65]},
     "right.tool.move_mm(back,35).right.gripper.curl_pct(65)"),
)


def evaluate(before, after, request):
    errors = {}
    for side in dual.SIDES:
        x, y, z, percent = request.get(side, [0, 0, 0, 50])
        target = [v+d/1000 for v, d in zip(before[side]["position_m"], (x, y, z))]
        mm = math.dist(target, after[side]["position_m"])*1000
        pp = abs(percent-after[side]["fraction"]*100)
        errors[side] = dict(mm=mm, pp=pp, ok=mm <= 15 and pp <= 8)
    return errors


class Recorder:
    def __init__(self, operator):
        self.operator = operator
        self.outputs = []

    def generate(self, chat):
        reply = self.operator.generate(chat)
        self.outputs.append(asdict(reply))
        return reply


def pair(model, benches, i, cases=CASES):
    from XPolicyLab.policy.RUA.agent import as_array, capabilities, residuals
    from XPolicyLab.utils.process_data import pack_robot_state, unpack_robot_state
    model.reset()
    require(not model.slots, "Reset retained an environment")
    slots = {2: i, 5: i+1}
    active = [5, 2]
    log = {}
    for idx, case in slots.items():
        b = benches[idx]
        driver = b.reset({}, {})
        log[idx] = dict(case=case, slot=idx, instruction=cases[case][0], expected_mm_pct=cases[case][1],
                        initial=driver.state(), frames=[], chunks=[], ticks=0)

    def observation(idx):
        b, entry = benches[idx], log[idx]
        state = unpack_robot_state(as_array(b.driver.state()), "ee", model.info)
        image = np.asarray(b.rgb())
        entry["frames"].append(hashlib.sha256(image.tobytes()).hexdigest())
        return dict(env_idx=idx, state=state, extra_info={"detailed_instruction": entry["instruction"]},
                    vision={"cam_head": {"color": image}})

    # Always update and consume in opposite orders, then remove finished slots.
    start = len(model.operator.outputs)
    while active:
        model.update_obs_batch([observation(idx) for idx in reversed(active)])
        chunks = model.get_action_batch(active)
        require(len(chunks) == len(active) and len(set(map(len, chunks))) == 1, "Unaligned batch")
        remaining = []
        for idx, chunk in zip(active, chunks):
            slot, b, entry = model.slots[idx], benches[idx], log[idx]
            require(1 <= len(chunk) <= 8, "Unexpected chunk size")
            for action in chunk:
                rows = pack_robot_state({"state": action}, "ee", model.info).reshape(2, 8)
                b.rig.advance(b.robot.controls(b.rig.joints(), rows))
            entry["ticks"] += len(chunk)
            entry["chunks"].append(len(chunk))
            require(entry["ticks"] <= 250, "Exceeded one RCL dispatch")
            if slot.pending or slot.queue:
                remaining.append(idx)
                continue
            after = b.driver.state()
            errors = evaluate(entry["initial"], after, entry["expected_mm_pct"])
            final = residuals(after, *slot.last) if slot.last else None
            entry.update(after=after, errors=errors, raw=slot.source, canonical=slot.canonical,
                         history=list(slot.memory), last_group=final,
                         passed=final is not None and final["within_reference"] and
                         all(m.get("within_reference") for m in slot.memory) and
                         all(v["ok"] for v in errors.values()))
        active = remaining
    outputs = model.operator.outputs[start:]
    require(len(outputs) == 2, "Expected one generation per slot")
    for idx, gen in zip((5, 2), outputs):
        require(gen["raw"] == log[idx].pop("raw"), "Wrong environment consumed the program")
        log[idx]["generation"] = gen
        entry = log[idx]
        reference = expand(cases[entry["case"]][2], capabilities(entry["initial"]))
        source = entry["canonical"]
        difference = (first_difference(compile_rcl(source), compile_rcl(reference))
                      if source else {"fields": ["rejected"]})
        entry.update(reference=reference, difference=difference, task_pass=entry["passed"] and difference is None)
    return [log[idx] for idx in slots]


def main():
    os.environ.setdefault("MUJOCO_GL", "egl")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dojo", type=Path, default=ROOT/".external/RoboDojo")
    p.add_argument("--assets", type=Path, default=DEFAULT)
    p.add_argument("--model", type=Path)
    p.add_argument("--out", type=Path, default=ROOT/"results/robodojo/bridge.json")
    p.add_argument("--replay", action="store_true", help="Use recorded generations. No weights required.")
    args = p.parse_args()
    sys.path.insert(0, str(args.dojo.resolve()))
    from XPolicyLab.policy.RUA import model as policy
    from XPolicyLab.policy.RUA.vision import MODEL, REVISION, Generation
    cfg = dict(env_cfg_type="arx_x5", action_type="ee", bench_name="RoboDojo", ckpt_name="qwen3vl", seed="0")
    if args.replay:
        original = json.loads(args.out.read_text())
        cfg.update(model_path=str(args.out.parent.resolve()))
        order = [k ^ 1 for k in range(len(CASES))]
        with patch.object(policy, "Operator") as mocked:
            mocked.return_value.generate.side_effect = [Generation(**original["cases"][k]["generation"]) for k in order]
            model = policy.Model(cfg)
    else:
        if args.out.exists():
            raise FileExistsError(args.out)
        if args.model:
            cfg.update(model_path=str(args.model.resolve()))
        model = policy.Model(cfg)
    model.operator = Recorder(model.operator)
    benches = {idx: Bench(args.assets, args.assets) for idx in (2, 5)}
    try:
        rows = [r for i in range(0, len(CASES), 2) for r in pair(model, benches, i)]
    finally:
        for b in benches.values():
            b.close()
    result = dict(model=MODEL, revision=REVISION, passed=sum(r["passed"] for r in rows),
                  task_pass=sum(r["task_pass"] for r in rows), cases=rows)
    if args.replay:
        if "task_pass" not in original:
            # The first two development logs only tracked final geometry.
            original["task_pass"] = result["task_pass"]
            for now, old in zip(rows, original["cases"], strict=True):
                old.update({k: now[k] for k in ("reference", "difference", "task_pass")})
        require(result == original, "Replayed RGB, program, chunk or physics changed")
    else:
        args.out.parent.mkdir(exist_ok=True, parents=True)
        with args.out.open("x") as file:
            json.dump(result, file, indent=2, ensure_ascii=False, allow_nan=False)
            file.write("\n")
    for row in rows:
        print(row["case"], row["passed"], row["chunks"], row["generation"]["raw"].replace("\n", " "))
    print(f"{result['passed']}/{len(rows)} endpoints, {result['task_pass']}/{len(rows)} with ordering")


if __name__ == "__main__":
    main()
