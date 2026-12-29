"""Synchronous, in-memory reference host. No network, clock, or actuator I/O."""

import math
import re
from copy import deepcopy
from uuid import uuid4

from .checker import check_group, validate
from .humanoid import FINGERS, make_tree
from .language import DIRECTIONS, RCLError, compile_rcl


def _product(q, p):
    """Hamilton product, xyzw order. Apply p, then q."""
    x, y, z, w = q
    a, b, c, d = p
    return [w*a + x*d + y*c - z*b, w*b - x*c + y*d + z*a,
            w*c + x*b - y*a + z*d, w*d - x*a - y*b - z*c]


def _apply(action, nodes, gain, step):
    path, op = action["target"], action["op"]
    node = nodes[path]
    cap = node["actions"][op]
    state = node["state"]
    if op in ("move", "step"):
        goal = [n * action["distance_m"] for n in DIRECTIONS[action["direction"]]]
        # Keep simulated readings stable at inclusive tolerance boundaries.
        actual = [round(n * gain, 12) for n in goal]
        unit, error = "m", round(math.dist(actual, goal), 12)
        pos = [round(p + d, 12) for p, d in zip(state["position_m"], actual)]
        state["position_m"] = pos
        if node["role"] in ("shin", "foot"):
            other = "foot" if node["role"] == "shin" else "shin"
            nodes[path.split(".")[0] + "." + other]["state"]["position_m"] = pos.copy()
        if node["role"] == "finger":
            state["fraction"] = None
            nodes[path.rsplit(".", 1)[0]]["state"]["fraction"] = None
    elif op == "rotate":
        half = action["angle_rad"] / 2
        goal = [0, 0, 0, math.cos(half)]
        goal["xyz".index(action["axis"])] = math.sin(half)
        actual = goal.copy()
        unit, error = "rad", 0
        state["orientation_xyzw"] = _product(actual, state["orientation_xyzw"])
    else:
        goal = actual = action["fraction"]
        unit, error = "fraction", 0
        state["fraction"] = actual
        if node["role"] == "hand":
            fingers = [nodes[path + "." + name] for name in FINGERS
                       if path + "." + name in nodes]
        else:
            fingers = [node]
            nodes[path.rsplit(".", 1)[0]]["state"]["fraction"] = None
        for finger in fingers:
            digit = finger["state"]
            digit["fraction"] = actual
            # Simple fixture for repeatable state transitions, not kinematics.
            digit["position_m"] = [0.09 - 0.06 * actual,
                                   digit["position_m"][1], -0.04 * actual]
    tolerance = cap["tolerance_" + unit]
    return dict(step=step, action=action, goal=goal, actual=actual, unit=unit,
                error=error, tolerance=tolerance,
                status="succeeded" if error <= tolerance else "failed")


class MockRobot:
    """One single-writer session. Snapshots and idempotency live in this object."""

    def __init__(self, model="dex", support="both", gain=1.0):
        if not math.isfinite(gain) or not 0 <= gain <= 1:
            raise ValueError("gain must be in [0, 1]")
        self._gain = gain
        self._tree = make_tree(model, support, uuid4().hex)
        self._nodes = {n["path"]: n for n in self._tree["nodes"]}
        self._history = {}

    def observe(self):
        return deepcopy(self._tree)

    def _prepare(self, snapshot, source):
        if snapshot != self._tree["snapshot"]:
            raise RCLError("STALE", "Observe again before submitting a new batch")
        program = compile_rcl(source)
        return program, validate(program, self._tree)

    def check(self, snapshot, source):
        try:
            _, ms = self._prepare(snapshot, source)
            return dict(status="valid", planned_ms=ms)
        except RCLError as exc:
            return dict(status="rejected", error=exc.detail)

    def run(self, request_id, snapshot, source):
        result = dict(request_id=request_id, before=snapshot,
                      after=self._tree["snapshot"], status="rejected",
                      elapsed_ms=0, reports=[])
        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", request_id):
            result["error"] = dict(code="BAD_ID", message="Invalid request ID")
            return result
        if request_id in self._history:
            original, previous = self._history[request_id]
            if original == (snapshot, source):
                return deepcopy(previous)
            result["error"] = dict(code="ID_CONFLICT", message="ID already used")
            return result
        try:
            program, _ = self._prepare(snapshot, source)
            self._tree["snapshot"] = result["after"] = uuid4().hex
            result["status"] = "failed"
            for i, group in enumerate(program["steps"]):
                if "wait_ms" in group:
                    result["elapsed_ms"] += group["wait_ms"]
                    continue
                actions = group["do"]
                check_group(actions, self._nodes, i)
                reports = [_apply(a, self._nodes, self._gain, i) for a in actions]
                result["reports"].extend(reports)
                result["elapsed_ms"] += max(a["ms"] for a in actions)
                if any(r["status"] == "failed" for r in reports):
                    raise RCLError("OUT_OF_TOLERANCE", "Observe before replanning", step=i)
            result["status"] = "succeeded"
        except RCLError as exc:
            result["error"] = exc.detail
        self._history[request_id] = (snapshot, source), deepcopy(result)
        return result
