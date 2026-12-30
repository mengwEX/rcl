"""Portable 6-DoF targets for two independent arms. No physics or hidden state."""

import math
from copy import deepcopy
from uuid import uuid4

from .checker import validate
from .language import DIRECTIONS, RCLError, compile_rcl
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


def _turn(q, axis, angle):
    """Left multiply an xyzw orientation by a world-frame rotation."""
    x, y, z = (value*math.sin(angle/2) for value in axis)
    w = math.cos(angle/2)
    i, j, k, r = q
    return unit([w*i+x*r+y*k-z*j, w*j-x*k+y*r+z*i, w*k+x*j-y*i+z*r, w*r-x*i-y*j-z*k])


def cartesian_group(start, group, scene):
    """Resolve one validated Cartesian group in a gravity-aligned workcell.

    Relative frames and named points are frozen for this group. The snapshot
    must contain the published tool orientation. A driver performs IK separately.
    """
    resolved = deepcopy(group)
    yaw = scene["body_yaw_rad"]
    c, s = math.cos(yaw), math.sin(yaw)

    def world(xyz):
        x, y, z = xyz
        return [c*x-s*y, s*x+c*y, z]

    for a in resolved.get("do", []):
        side, _, part = a["target"].partition(".")
        if side not in SIDES or part != ("gripper" if a["op"] == "curl" else "tool"):
            raise RCLError("UNSUPPORTED", "Expected a tool or gripper in the dual-arm sampler")
        if a["op"] in ("curl", "pose"):
            continue
        p = start[side]["position_m"]
        q = start[side]["orientation_xyzw"]
        if a["op"] == "reach":
            p = scene["objects"][a["ref"]]["position_m"] if "ref" in a else a["position_m"]
            if a["mode"] == "track":
                # Nominal setpoints are immediate. Local feedback control may
                # still rate-limit motion toward this point.
                a["_track_point"] = True
        elif a["op"] == "move" and a["frame"] == "body":
            vec = world(DIRECTIONS[a["direction"]])
            p = [x+u*a["distance_m"] for x, u in zip(p, vec)]
        elif a["op"] == "rotate" and a["frame"] == "body":
            axis = world([int(k == a["axis"]) for k in "xyz"])
            q = _turn(q, axis, a["angle_rad"])
        else:
            raise RCLError("UNSUPPORTED", "Expected a Cartesian action in the dual-arm sampler")
        a.update(op="pose", position_m=list(p), orientation_xyzw=list(q))
    return resolved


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
                target[side].update(interpolate(start[side], action, 1.0 if action.get("_track_point") else t))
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
        resolved = cartesian_group(state, group, tree["scene"])
        samples.extend(sample_group(state, resolved, tree["scene"]["tick_ms"]))
        state = samples[-1]
    return samples
