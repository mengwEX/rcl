"""Reproducible, hand-written RCL planners. No joint, reward or simulator access."""

import math
from pathlib import Path

import numpy as np

from rcl.language import PROFILE, SCENE_PROFILE

# Hold-out protocol. Collect all seeds for every variant, including instant wins.
CASES = {
    "stand": ("fixed", "balance", "motions"),
    "reach": ("axis", "target", "corrected"),
    "push": ("direct", "sweep", "recover"),
}


PATH_CASES = {"push": ("recover", "packed", "guarded")}


SUITES = {
    "initial": CASES,
    "paths": PATH_CASES,
    "portable": {"stand": ("portable",)},
    "fingers": {"stand": ("fingers",)},
}
SUITE_ROBOTS = {
    "initial": ("h1hand", "h1"),
    "paths": ("h1hand", "h1"),
    "portable": ("h1hand", "h1", "g1"),
    "fingers": ("h1hand", "g1"),
}


def case(arg):
    robot, task, variant, seed = arg.split("/")
    return robot, task, variant, int(seed)


def config(task, variant):
    if not any(variant in suite.get(task, ()) for suite in SUITES.values()):
        raise ValueError(f"Unknown variant {task}/{variant}")
    return dict(
        profile=PROFILE if variant in ("fixed", "axis") else SCENE_PROFILE,
        compensate=variant == "corrected", balance=variant != "fixed",
    )


def header(profile):
    return f'rcl("{profile}")'


def motion_script(fingers):
    parts = [".body.stand(2000ms)"]
    for direction in ("up", "left", "right", "down", "back", "forward"):
        parts.append(f".left.hand.move({direction},8cm,body,800ms)")
    if fingers:
        parts.extend(f".left.hand.index.curl({value}%,400ms)" for value in (30, 60, 90, 0))
    for direction in ("up", "down"):
        parts.append(".parallel(" + ",".join(
            f"{side}.hand.move({direction},10cm,body,800ms)" for side in ("left", "right")) + ")")
    return "".join(parts)


def axis_command(scene):
    """A 0.1 planner with access to exactly the same external scene as 0.2."""
    current = np.array(scene["sites"]["left.hand"]["position_m"])
    goal = np.array(scene["objects"]["goal"]["position_m"])
    c, s = math.cos(scene["body_yaw_rad"]), math.sin(scene["body_yaw_rad"])
    rotation = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
    delta = rotation.T @ (goal - current)
    if np.linalg.norm(delta) < 0.05:
        return ".wait(1000ms)"
    axes = [("forward", "back"), ("left", "right"), ("up", "down")]
    for i in np.argsort(-np.abs(delta)):
        direction = axes[i][int(delta[i] < 0)]
        distance = min(4, abs(delta[i]))
        # Avoid asking for an off-workspace intermediate point on a rotated body.
        while distance > 0.001:
            endpoint = current + math.copysign(distance, delta[i]) * rotation[:, i]
            if np.all(endpoint >= [-2.499, -2.499, 0.201]) and np.all(endpoint <= [24, 2.499, 1.999]):
                return f".left.hand.move({direction},{distance:.6f}m,body,1000ms)"
            distance *= 0.5
    return ".wait(1000ms)"


def reach(xy, z, ms, linear=True):
    x, y = np.clip(xy, [0.18, -0.88], [1.35, 0.88])
    mode = "linear," if linear else ""
    return f".left.hand.reach({x:.5f}m,{y:.5f}m,{z:.3f}m,world,{mode}{ms}ms)"


def xy(scene):
    objects = scene["objects"]
    return (np.array(objects["box"]["position_m"][:2]),
            np.array(objects["goal"]["position_m"][:2]),
            np.array(scene["sites"]["left.hand"]["position_m"][:2]))


def push(scene, variant):
    """Yield source, receive fresh scene after each batch. Stop on terminal state."""
    box, goal, hand = xy(scene)
    direction = (goal - box) / max(np.linalg.norm(goal - box), 1e-8)
    if variant == "direct":
        yield reach(box - 0.22 * direction, 1.02, 1200, False)
        yield reach(goal + 0.1 * direction, 1.02, 1400)
        return
    approach = box - 0.23 * direction + [0, 0.04]
    scene = yield reach([0.36, approach[1]], 1.11, 500, False)
    scene = yield reach(approach, 1.06, 1000)
    scene = yield reach(goal + [0, 0.04], 1.06, 1300)
    if variant == "recover":
        yield from recover(scene)


def recover(scene):
    for _ in range(2):
        box, goal, hand = xy(scene)
        gap = np.linalg.norm(goal - box)
        if gap > 0.6 or scene["objects"]["box"]["position_m"][2] < 0.85:
            return
        direction = (goal - box) / max(gap, 0.01)
        # Traverse the shorter side of an arc around the *observed* box.
        # Passing through the box while repositioning was a major failure mode.
        from_angle = np.arctan2(*(hand - box)[::-1])
        to_angle = np.arctan2(*(-direction)[::-1])
        turn = (to_angle - from_angle + np.pi) % (2 * np.pi) - np.pi
        for angle in np.linspace(from_angle, from_angle + turn, 4):
            point = box + 0.28 * np.array([np.cos(angle), np.sin(angle)])
            scene = yield reach(point, 1.12, 240)
        approach = box - 0.28 * direction + [0, 0.03]
        scene = yield reach(approach, 1.03, 600)
        scene = yield reach(goal + [0, 0.03], 1.03, 900)


def programs(task, variant, tree, scene):
    """Finish the full time limit. Wait preserves the local feedback controller."""
    if task == "stand" and variant in ("portable", "fingers"):
        script = Path(__file__).resolve().parents[1] / "examples" / "sim" / f"{variant}.rcl"
        source = script.read_text(encoding="utf-8")
        if not source.startswith(header(SCENE_PROFILE)):
            raise ValueError("Expected a portable 0.2 script")
        scene = yield source.removeprefix(header(SCENE_PROFILE))
    if task == "stand" and variant == "motions":
        fingers = any(n["path"] == "left.hand.index" for n in tree["nodes"])
        scene = yield motion_script(fingers)
    if task == "push":
        if variant in ("packed", "guarded"):
            from .paths import push_path
            options = {}
            if variant == "guarded" and tree["robot"] == "h1-push-v0":
                # The H1 has no Shadow hand beyond its tracked site.
                options = dict(lag=0.30, shift=0, travel=2100, radius=0.23, correction=0)
            yield from push_path(scene, variant == "guarded", **options)
        else:
            yield from push(scene, variant)
        # The driver fills remaining ticks with monitored waits after the push.
        return
    while scene["remaining_ms"]:
        ms = min(10000, scene["remaining_ms"])
        if task == "stand":
            source = f".body.stand({ms}ms)" if variant != "fixed" and ms >= 500 else f".wait({ms}ms)"
        elif variant == "axis":
            source = axis_command(scene)
        else:
            source = f".left.hand.reach(goal,{ms}ms)"
        scene = yield source
