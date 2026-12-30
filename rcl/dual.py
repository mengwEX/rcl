"""Portable 6-DoF targets for two independent arms. No physics or hidden state."""

import math
from copy import deepcopy
from uuid import uuid4

from .checker import validate
from .language import compile_rcl
from .pose import interpolate, unit
from .profiles import DUAL_PROFILE

SIDES = ("left", "right")


def describe(states, *, robot, tick_ms, low_m, high_m, tolerance_m, tolerance_rad,
             tolerance_fraction, tick=0, remaining_ms=None):
    """Describe a common world frame and explicitly independent gripper resources."""
    nodes = [dict(path="body", role="body", actions={}, state={})]
    scene = dict(frame="world", tick_ms=tick_ms, tick=tick, remaining_ms=remaining_ms,
                 body_origin_m=[0, 0, 0], body_yaw_rad=0, sites={}, objects={})
    base = dict(enabled=True, min_ms=tick_ms, max_ms=10000)
    for side in SIDES:
        tool, gripper = side + ".tool", side + ".gripper"
        state = states[side]
        p = list(state["position_m"])
        f = state["fraction"]
        if len(p) != 3 or not all(math.isfinite(x) for x in p) or not 0 <= f <= 1:
            raise ValueError("Invalid tool observation")
        q = unit(state["orientation_xyzw"])
        scene["sites"][tool] = dict(site=side + "_tcp", position_m=p)
        pose = dict(base, locks=[tool], frame="world", low_m=list(low_m), high_m=list(high_m),
                    tolerance_m=tolerance_m, tolerance_rad=tolerance_rad)
        curl = dict(base, locks=[gripper], min_fraction=0, max_fraction=1,
                    tolerance_fraction=tolerance_fraction)
        nodes.extend([
            dict(path=side, role="arm", state={}, actions={}),
            dict(path=tool, role="tool", state=dict(position_m=p, orientation_xyzw=q),
                 actions=dict(pose=pose)),
            dict(path=gripper, role="gripper", state=dict(fraction=f), actions=dict(curl=curl)),
        ])
    return dict(profile=DUAL_PROFILE, robot=robot, nodes=nodes, scene=scene)


def observe(states, **limits):
    """An immutable input snapshot for planning without a live session."""
    return dict(describe(states, **limits), snapshot=uuid4().hex)


def read_states(tree):
    nodes = {node["path"]: node for node in tree["nodes"]}
    states = {}
    for side in SIDES:
        tool = side + ".tool"
        states[side] = dict(
            position_m=list(tree["scene"]["sites"][tool]["position_m"]),
            orientation_xyzw=unit(nodes[tool]["state"]["orientation_xyzw"]),
            fraction=nodes[side + ".gripper"]["state"]["fraction"])
    return states


def _decimal(v):
    if not math.isfinite(v):
        raise ValueError("Non-finite action")
    result = f"{v:.6f}".rstrip("0").rstrip(".")
    return "0" if result == "-0" else result


def program(knots):
    """Write timed, synchronized waypoints as ordinary, auditable RCL source."""
    lines = [f'rcl("{DUAL_PROFILE}")']
    for duration, target in knots:
        calls = []
        for side in SIDES:
            row = target[side]
            xyz = ",".join(_decimal(x) + "m" for x in row["position_m"])
            q = ",".join(map(_decimal, unit(row["orientation_xyzw"])))
            pct = _decimal(row["fraction"] * 100)
            calls.append(f"{side}.tool.pose({xyz},xyzw({q}),world,{duration}ms)")
            calls.append(f"{side}.gripper.curl({pct}%,{duration}ms)")
        lines.append(".parallel(" + ",".join(calls) + ")")
    return "\n".join(lines)


def sample_group(start, group, tick_ms):
    """Sample a validated group from its starting state. Yield after each tick."""
    actions = group.get("do", [])
    duration = max((a["ms"] for a in actions), default=group.get("wait_ms"))
    for elapsed in range(tick_ms, duration+1, tick_ms):
        target = deepcopy(start)
        for action in actions:
            side = action["target"].split(".", 1)[0]
            t = min(1.0, elapsed / action["ms"])
            if action["op"] == "pose":
                target[side].update(interpolate(start[side], action, t))
            elif action["op"] == "curl":
                f = start[side]["fraction"]
                target[side]["fraction"] = f + t*(action["fraction"]-f)
            else:
                raise ValueError("Sampler supports only pose and curl")
        yield target


def plan(source, tree):
    """Compile and preflight a reference stream. No success claim or dispatch."""
    if tree["profile"] != DUAL_PROFILE:
        raise ValueError("Expected a dual_arm/0.3 tree")
    ir = compile_rcl(source)
    validate(ir, tree)
    state = read_states(tree)
    samples = []
    for group in ir["steps"]:
        samples.extend(sample_group(state, group, tree["scene"]["tick_ms"]))
        state = samples[-1]
    return samples
