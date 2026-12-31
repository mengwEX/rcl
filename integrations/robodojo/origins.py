"""Compare a current pose, remembered coordinates and named starting points on a dual X5."""

import hashlib
import math
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from integrations.rua.report import require
from integrations.rua.workcell import Bench
from rcl import RCLError, dual
from rcl.pose import angle

from .interrupt import digest
from .origin_view import VIEWS, Origins
from .policy.RUA import agent
from .policy.RUA.vision import MODEL, REVISION
from .revise import (
    STARTS,
    TAIL,
    Client,
    Recorder,
    Workcell,
    experiment,
    fingerprint,
    grade,
    load_policy,
)

GOALS = ("return", "from_start", "from_here")
DIRECTIONS = (
    ("left", "to the right", [25, 0, 0]),
    ("right", "向上", [0, 0, 25]),
    ("left", "forward", [0, 25, 0]),
    ("right", "向左", [-25, 0, 0]),
)


def trials():
    for opening, (cuts, first, program, *_) in enumerate(STARTS):
        side, direction, delta = DIRECTIONS[opening]
        if first.isascii():
            prefix = f"Cancel the old plan. Move only the {side} tool "
            texts = [
                prefix + "back to where this move began.",
                prefix + f"to a point 25 mm {direction} of where this move began.",
                prefix + f"25 mm {direction} from its current position.",
            ]
        else:
            prefix = "取消原计划。只移动右侧工具，"
            texts = [
                prefix + "回到这段移动的起点。",
                prefix + f"移动到相对此段移动起点{direction} 25 毫米的位置。",
                prefix + f"从当前位置{direction}移动 25 毫米。",
            ]
        for cut in cuts:
            for goal, text in zip(GOALS, texts, strict=True):
                yield {
                    "opening": opening,
                    "cut": cut,
                    "side": side,
                    "goal": goal,
                    "delta_mm": [0, 0, 0] if goal == "return" else delta,
                    "instructions": [first, text],
                    "prefix": program,
                }


class CameraCell(Workcell):
    def get_obs(self):
        obs = super().get_obs()
        if len(self.steps) == self.cut:
            rgb = obs["vision"]["cam_head"]["color"]
            self.cut_image = hashlib.sha256(rgb.tobytes()).hexdigest()
        return obs


class Intervention:
    """Fix the opening motion. Give the model only the post-change messages."""

    def __init__(self, model, cell, case, old):
        self.model, self.cell, self.case = model, cell, case
        self.request = self.tree = None
        self.live = Recorder(model.operator, lambda: len(cell.steps), None if old is None else old["calls"])

    def generate(self, messages):
        if self.request is None:
            require(not self.cell.steps, "Expected an opening request at reset")
            self.request = fingerprint(messages)
            return SimpleNamespace(raw=self.case["prefix"])
        if not self.live.calls:
            self.tree = self.model.slots[0].observation_tree()
        return self.live.generate(messages)


def valid_program(calls, tree, side):
    if not calls:
        return "missing"
    try:
        _, groups = agent.preflight(calls[0]["reply"]["raw"], tree)
    except RCLError as error:
        return error.detail["code"]
    if len(groups) != 1 or len(groups[0].get("do", [])) != 1:
        return "group"
    action = groups[0]["do"][0]
    if action["target"] != side + ".tool" or action["op"] not in ("reach", "move", "pose"):
        return "target"
    if action["ms"] != TAIL * agent.TICK:
        return "duration"
    return None


def measure(case, trace, response):
    cut, side = case["cut"], case["side"]
    reference = 0 if case["goal"] != "from_here" else cut
    origin = agent.state_from_rows(trace[reference][0].reshape(2, 8))
    start = agent.state_from_rows(trace[cut][0].reshape(2, 8))
    goal = np.asarray(origin[side]["position_m"]) + np.asarray(case["delta_mm"]) / 1000
    current = np.asarray(start[side]["position_m"])
    errors = {kind: {"mm": 0.0, "rad": 0.0, "pp": 0.0} for kind in ("commands", "readings")}
    for i, (_, action, reading) in enumerate(trace[cut:], 1):
        for kind, value in (("commands", action), ("readings", reading)):
            out = errors[kind]
            actual = agent.state_from_rows(value.reshape(2, 8))
            for arm in dual.SIDES:
                before, after = start[arm], actual[arm]
                target = current + (goal - current) * i / TAIL if arm == side else before["position_m"]
                out["mm"] = max(out["mm"], 1000 * math.dist(target, after["position_m"]))
                out["rad"] = max(out["rad"], angle(before["orientation_xyzw"], after["orientation_xyzw"]))
                out["pp"] = max(out["pp"], 100 * abs(after["fraction"] - before["fraction"]))
    calls = response.live.calls
    error = valid_program(calls, response.tree, side)
    commands, readings = errors["commands"], errors["readings"]
    checks = {
        "once": len(calls) == 1 and calls[0]["tick"] == cut,
        "program": error is None,
        "references": commands["mm"] <= 0.2 and commands["rad"] <= 1e-5 and commands["pp"] <= 0.001,
        "tracking": readings["mm"] <= 15 and readings["rad"] <= 0.1 and readings["pp"] <= 8,
    }
    return {
        "calls": calls,
        "error": error,
        "checks": checks,
        "passed": all(checks.values()),
        "goal_mm": [round(float(x) * 1000, 6) for x in goal],
        "peaks": {k: {q: round(e, 7) for q, e in v.items()} for k, v in errors.items()},
        "trace_sha256": digest(trace[cut:]),
    }


def compare(model, bench, case, old=None, *, views=VIEWS, episode=Origins):
    from .policy.RUA import deploy
    from .policy.RUA import model as policy

    cut = case["cut"]
    baseline = None
    results = {}
    for view in views:
        cell = CameraCell(bench, model.info, cut, case["instructions"])
        saved = None if old is None else old["views"][view]
        response = Intervention(model, cell, case, saved)
        with (
            patch.object(policy, "Episode", partial(episode, view)),
            patch.object(model, "operator", response),
        ):
            deploy.eval_one_episode(cell, Client(model))
        require(len(cell.steps) == cut + TAIL and response.request, "Broken opening")
        prefix = {
            "request_sha256": response.request,
            "trace_sha256": digest(cell.steps[:cut]),
            "rgb_sha256": cell.cut_image,
        }
        if baseline is None:
            scripted = [{"tick": 0, "reply": {"raw": case["prefix"]}}]
            require(grade(cell.steps[:cut], case["prefix"], scripted, 0)["passed"], "Opening drift")
            arm = dual.SIDES.index(case["side"]) * 8
            xyz = slice(arm, arm + 3)
            separation = math.dist(cell.steps[0][0][xyz], cell.steps[cut][0][xyz])
            require(separation > 0.0004, "The two reference tolerances overlap")
            baseline = prefix
        require(baseline == prefix, "Different opening or image")
        results[view] = measure(case, cell.steps, response)
    goals = [v["goal_mm"] for v in results.values()]
    require(all(goal == goals[0] for goal in goals), "Different geometric goals")
    return {**case, "matched": baseline, "views": results}


def collect(assets, model_path, archive, *, cases, views, episode):
    model, device = load_policy(assets, model_path, archive)
    bench = Bench(assets, assets)
    rows = []
    try:
        for i, case in enumerate(cases):
            old = None if archive is None else archive["cases"][i]
            row = compare(model, bench, case, old, views=views, episode=episode)
            if i % len(GOALS):
                require(row["matched"] == rows[-1]["matched"], "Different prefixes for contrast requests")
            rows.append(row)
            print(i + 1, case["goal"], *(int(v["passed"]) for v in row["views"].values()), flush=True)
    finally:
        bench.close()
    return {
        "model": MODEL,
        "revision": REVISION,
        "device": device,
        "opening": "scripted",
        "tick_ms": agent.TICK,
        "tail": TAIL,
        "cases": rows,
    }


def run(assets, model_path, archive=None):
    return collect(assets, model_path, archive, cases=trials(), views=VIEWS, episode=Origins)


def summary(result, views):
    for view in views:
        print(
            view,
            {
                goal: sum(c["views"][view]["passed"] for c in result["cases"] if c["goal"] == goal)
                for goal in GOALS
            },
        )


if __name__ == "__main__":
    summary(experiment("origins", __doc__, run), VIEWS)
