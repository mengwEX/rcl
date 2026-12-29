"""Synchronous, in-memory reference host. No network, clock, or actuator I/O."""

import math
from uuid import uuid4

from .session import Session
from .humanoid import FINGERS, make_tree
from .language import DIRECTIONS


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


class MockRobot(Session):
    """One single-writer session. Snapshots and idempotency live in this object."""

    def __init__(self, model="dex", support="both", gain=1.0):
        if not math.isfinite(gain) or not 0 <= gain <= 1:
            raise ValueError("gain must be in [0, 1]")
        self._gain = gain
        self._bind(make_tree(model, support, uuid4().hex))

    def _execute_step(self, step, group, result):
        if "wait_ms" in group:
            result["elapsed_ms"] += group["wait_ms"]
            return
        actions = group["do"]
        result["reports"].extend(_apply(a, self._nodes, self._gain, step) for a in actions)
        result["elapsed_ms"] += max(a["ms"] for a in actions)
