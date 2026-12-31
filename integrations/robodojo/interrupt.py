"""Replay instruction withdrawal at both sides of an X5 chunk boundary in independent MuJoCo cells."""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from integrations.rua.assets import DEFAULT, ROOT
from integrations.rua.report import require
from integrations.rua.workcell import Bench

HORIZON = 40
CUTS = (1, 7, 8, 9, 19, 20)
CHANGE = ("missing_instruction", "missing_head", "replace")
FIRST = "Raise the left tool 80 mm, then set its gripper to 80% closed."
OTHER = "Raise the right tool 60 mm, then set its gripper to 70% closed."
REPLACE = "Wait here."
PROGRAMS = {
    FIRST: "left.tool.move_mm(up,80).left.gripper.curl_pct(80)",
    OTHER: "right.tool.move_mm(up,60).right.gripper.curl_pct(70)",
    REPLACE: "wait_ms(320)",
}


class Client:
    """Call the same policy methods locally. Only generation is scripted."""

    def __init__(self, model):
        self.model = model
        self.calls = []
        model.operator.generate.side_effect = self.generate

    def generate(self, messages):
        text = messages[-1]["content"][-1]["text"]
        request = json.loads(text)["instruction"]
        self.calls.append(request)
        return SimpleNamespace(raw=PROGRAMS[request])

    def call(self, func_name, obs=None):
        method = getattr(self.model, func_name)
        return method() if obs is None else method(obs)


class Workcell:
    def __init__(self, model, benches, change=None, cut=HORIZON):
        self.benches, self.info = benches, model.info
        self.robot_action_dim_info, self.action_type = self.info, "ee"
        self.change, self.cut, self.tick = change, cut, 0
        self.steps = {idx: [] for idx in benches}
        for bench in benches.values():
            bench.reset({}, {})

    def is_episode_end(self):
        return self.tick == HORIZON

    def get_running_env_idx_list(self):
        return [5, 2]

    def read(self, idx):
        from .policy.RUA.agent import as_array
        return as_array(self.benches[idx].driver.state())

    def get_obs_batch(self, ids):
        from XPolicyLab.utils.process_data import unpack_robot_state

        result = []
        for idx in ids:
            update = self.change if idx == 5 and self.tick >= self.cut else None
            detail = FIRST if idx == 5 else OTHER
            if update == "missing_instruction":
                detail = ""
            if update == "replace":
                detail = REPLACE
            cameras = ({} if update == "missing_head" else
                       {"cam_head": {"color": np.asarray(self.benches[idx].rgb())}})
            result.append(dict(env_idx=idx, state=unpack_robot_state(self.read(idx), "ee", self.info),
                               extra_info={"detailed_instruction": detail}, vision=cameras))
        return result

    def take_action_batch(self, actions, ids):
        from XPolicyLab.utils.process_data import pack_robot_state

        require(ids == [5, 2] and len(actions) == 2, "Lost an active slot")
        for idx, action in zip(ids, actions, strict=True):
            bench = self.benches[idx]
            rows = pack_robot_state({"state": action}, "ee", self.info).reshape(2, 8)
            before = self.read(idx)
            bench.rig.advance(bench.robot.controls(bench.rig.joints(), rows))
            self.steps[idx].append((before, rows.ravel(), self.read(idx)))
        self.tick += 1


def digest(rows):
    return hashlib.sha256(np.asarray(rows, dtype="<f4").tobytes()).hexdigest()


def measure(env, control, calls):
    steps, cut = env.steps[5], env.cut
    require(len(steps) == HORIZON and cut < HORIZON, "Wrong simulation length")
    require(digest(steps[:cut]) == digest(control.steps[5][:cut]), "Changed prefix")
    require(digest(env.steps[2]) == digest(control.steps[2]), "The other slot changed")
    require(calls[:2] == [FIRST, OTHER] and all(c == REPLACE for c in calls[2:]),
            "Generated an unexpected program")
    tail = np.asarray(steps[cut:], dtype=np.float64)
    start = tail[0, 0]
    # A hold copies a recent observed pose. Compare each issued reference to
    # all observations since withdrawal, never to a future measurement.
    mismatches = sum(not np.any(np.all(np.abs(tail[:i+1, 0] - action) <= 1e-6, axis=1))
                     for i, action in enumerate(tail[:, 1]))
    return dict(change=env.change, cut=cut, after_ticks=len(tail), fresh_wait_calls=len(calls)-2,
                non_hold_references=mismatches, passed=mismatches == 0,
                first_z_reference_mm=round(float(1000*(tail[0, 1, 2]-start[2])), 5),
                peak_z_rise_mm=round(float(1000*max(0., np.max(tail[:, 2, 2]-start[2]))), 5),
                peak_closure_change_pp=round(float(100*np.max(np.abs(tail[:, 2, 7]-start[7]))), 5),
                prefix_sha256=digest(steps[:cut]), trace_sha256=digest(steps))


def run(assets):
    from .policy.RUA import agent, deploy
    from .policy.RUA import model as policy
    cfg = dict(env_cfg_type="arx_x5", action_type="ee", model_path=str(assets.resolve()))
    with patch.object(policy, "Operator"):
        model = policy.Model(cfg)
    benches = {idx: Bench(assets, assets) for idx in (5, 2)}

    def execute(*args):
        env = Workcell(model, benches, *args)
        client = Client(model)
        deploy.eval_one_episode_batch(env, client)
        return env, client.calls

    try:
        control, calls = execute()
        require(calls == [FIRST, OTHER], "Expected one complete program on each arm")
        for idx, arm in ((5, 0), (2, 8)):
            path = np.asarray(control.steps[idx])
            require(path[-1, 2, arm+2] - path[0, 0, arm+2] > .04, "Control did not lift")
            require(path[0, 0, arm+7] - path[-1, 2, arm+7] > .1, "Control did not close")
        rows = []
        for change in CHANGE:
            for cut in CUTS:
                env, calls = execute(change, cut)
                rows.append(measure(env, control, calls))
    finally:
        for bench in benches.values():
            bench.close()
    return dict(operator="scripted", tick_ms=agent.TICK, horizon=HORIZON, programs=PROGRAMS,
                controls={str(i): digest(trace) for i, trace in control.steps.items()},
                passed=sum(row["passed"] for row in rows), cases=rows)


def compare(before, after):
    """Compare the current replay with the archived adapter on matching prefixes."""
    for key in ("tick_ms", "operator", "horizon", "programs", "controls"):
        require(before[key] == after[key], "Changed control or task")
    changes = [(kind, cut) for kind in CHANGE for cut in CUTS]
    for record in (before, after):
        rows = record["cases"]
        require([(r["change"], r["cut"]) for r in rows] == changes, "Changed interruption schedule")
        require(record["passed"] == sum(r["passed"] for r in rows), "Inconsistent passes")
        for row in rows:
            require(row["after_ticks"] == HORIZON-row["cut"] and
                    type(row["non_hold_references"]) is int and
                    0 <= row["non_hold_references"] <= row["after_ticks"] and
                    row["passed"] is (row["non_hold_references"] == 0), "Invalid hold count")
    for old, new in zip(before["cases"], after["cases"], strict=True):
        require(old["prefix_sha256"] == new["prefix_sha256"], "Unmatched intervention prefix")
        require(new["passed"] and new["first_z_reference_mm"] == 0 and
                (new["fresh_wait_calls"] > 0) == (new["change"] == "replace"),
                "Expected an observed hold or a new wait program")
    for label, record in (("earlier", before), ("current", after)):
        print(label, record["passed"], "passes,", sum(r["non_hold_references"] for r in record["cases"]),
              "non-hold references in", sum(r["after_ticks"] for r in record["cases"]), "steps")


def main():
    os.environ.setdefault("MUJOCO_GL", "egl")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dojo", type=Path, default=ROOT/".external/RoboDojo")
    parser.add_argument("--assets", type=Path, default=DEFAULT)
    parser.add_argument("--out", type=Path, default=ROOT/"results/robodojo/interrupt.json")
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--compare", type=Path, help="Also compare an earlier archive with this replay")
    args = parser.parse_args()
    if args.compare and not args.replay:
        parser.error("--compare requires --replay")
    if not args.replay and args.out.exists():
        raise FileExistsError(args.out)
    sys.path.insert(0, str(args.dojo.resolve()))
    result = run(args.assets)
    if args.replay:
        require(result == json.loads(args.out.read_text()), "Changed result or physical trace")
        if args.compare:
            compare(json.loads(args.compare.read_text()), result)
    else:
        with args.out.open("x") as f:
            json.dump(result, f, allow_nan=False, indent=2)
            f.write("\n")
    for name in CHANGE:
        rows = [r for r in result["cases"] if r["change"] == name]
        print(name, [r["non_hold_references"] for r in rows],
              "peak rise mm", max(r["peak_z_rise_mm"] for r in rows),
              "peak closure change pp", max(r["peak_closure_change_pp"] for r in rows))
    print(result["passed"], "of", len(result["cases"]), "without a non-hold reference after the change")


if __name__ == "__main__":
    main()
