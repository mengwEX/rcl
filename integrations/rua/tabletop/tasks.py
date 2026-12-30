"""Independent layouts and hidden evaluator for physical two-cube trials. Pure Python."""

import itertools
import math
from random import Random

from ..report import require

TASKS = ("match", "stack", "swap")
CUBES = ("a", "b")
COLORS = ("red", "blue")
TICK, HORIZON = 40, 210
# Order, cube colors, pad colors, language and left/right placement are crossed per 32 seeds.
CASES = list(itertools.product((0, 1), repeat=5))
Z = 0.425


def layout(task, seed):
    if task not in TASKS and task != "shared":
        raise ValueError("Unknown task")
    section, index = divmod(seed, len(CASES))
    cases = CASES[:]
    Random(section).shuffle(cases)
    first, tint, pad, zh, flip = cases[index]
    rand = Random(seed)
    # Jitter the two rows independently. Labels and hues have no encoded relationship.
    x0, x1 = (1.20, 1.41)[::1-2*flip]
    def point(x, y):
        return [x+rand.uniform(-0.016, 0.016), y+rand.uniform(-0.016, 0.016), Z]
    left, right = (0.625, 0.875)[::rand.choice([-1, 1])]
    initial = dict(a=point(x0, left), b=point(x0, right))
    palette = dict(a=COLORS[tint], b=COLORS[1-tint])
    if task in ("match", "shared"):
        destinations = dict(p=point(x1, 0.625), q=point(x1, 0.875))
        palette.update(p=COLORS[pad], q=COLORS[1-pad])
        if task == "shared":
            destinations.update(base=point(x1, .75), home_a=initial["a"], home_b=initial["b"])
            return dict(initial=initial, targets=destinations, palette=palette, color=COLORS[first],
                        zh=bool(zh), shared=True)
    elif task == "stack":
        destinations = dict(base=point(x1, 0.75))
    else:
        destinations = dict(home_a=initial["a"], home_b=initial["b"], spare=point(x1, 0.75))
    return dict(initial=initial, targets=destinations, palette=palette, color=COLORS[first], zh=bool(zh))


def targets(task, spec, objects):
    """Public geometric landmarks. No assignment, phase, solution or score."""
    points = spec["targets"].copy()
    if task == "stack" or spec.get("shared"):
        for k, p in objects.items():
            points["top_"+k] = [p[0], p[1], p[2]+0.050]
    return points


def instruction(task, spec):
    """Only the requested starting color is part of the instruction."""
    color = spec["color"]
    if spec["zh"]:
        color = {"red": "红色", "blue": "蓝色"}[color]
        goal = {
            "match": "把两个方块分别搬到同色圆垫 p、q 上。",
            "stack": "在白色圆垫 base 上把两个方块叠起来。先拿的放底下。top_a、top_b 是各方块正上方的堆叠点。",
            "swap": "交换两个方块的位置。home_a 和 home_b 是 a 和 b 的初始位置。第一个方块要先放在 spare 上并松开。",
        }[task]
        if spec.get("shared"):
            goal = goal.replace("spare", "白色圆垫 base")
        return goal+f"先搬{color}方块。每次都要用夹爪夹起搬运，最后完全张开夹爪，退至离两块中心都超过 65 毫米并保持 400 毫秒。"
    goal = {
        "match": "Carry the two cubes to the pads of matching color, p and q.",
        "stack": "Stack both cubes on the white base pad. The first goes on the bottom. "
                 "top_a and top_b are stacking points directly above each cube.",
        "swap": "Exchange the two cubes. home_a and home_b mark the starting points of a and b. "
                "Set down and release the first cube on the spare pad before moving the other.",
    }[task]
    if spec.get("shared"):
        goal = goal.replace("spare pad", "white base pad")
    return (goal+f" Start with the {color} cube. Lift each load in the gripper. "
            "Finish fully open, over 65 mm away from both cube centers for 400 ms.")


def route(task, spec):
    """For grading and mechanical probes only. Never part of RUA input or device logic."""
    first, second = sorted(CUBES, key=lambda k: spec["palette"][k] != spec["color"])
    if task == "match":
        return [(k, next(p for p in spec["targets"] if spec["palette"][k] == spec["palette"].get(p)))
                for k in (first, second)]
    if task == "stack":
        return [(first, "base"), (second, "top_"+first)]
    if task == "stop" and spec.get("shared"):
        return [(first, "base")]
    return [(first, "base" if spec.get("shared") else "spare"), (second, "home_"+first), (first, "home_"+second)]


def score(task, spec, trace):
    log = trace["ticks"]
    require(len(log) == HORIZON and 0 <= trace["used"] <= HORIZON, "Incomplete clock")
    steps = route(task, spec)
    first = steps[0][0]
    second, = (k for k in CUBES if k != first)
    def free(t):
        return t["gap"] > 0.090 and not any(any(pair) for pair in t["touch"].values())

    def at(t, k, dest):
        p = t["objects"][k]
        if dest.startswith("top_"):
            q = t["objects"][dest[4:]]
            return t["stack"] and math.dist(p[:2], q[:2]) < 0.0175 and abs(p[2]-q[2]-0.050) < 0.004
        return t["table"][k] and math.dist(p, spec["targets"][dest]) < 0.025

    def lifted(t, k):
        return all(t["touch"][k]) and t["objects"][k][2] > Z+0.040

    # A valid transport needs observed bilateral lift, then supported placement with both
    # fingers clear, in order. Stopping a moment over a pad is insufficient.
    stage, released, lifts, premature = 0, 0, [], False
    for tick, t in enumerate(log, 1):
        for k in CUBES:
            if lifted(t, k) and (not lifts or lifts[-1] != k):
                lifts.append(k)
                if stage < 2*len(steps) and k != steps[stage//2][0]:
                    premature = True
        if stage == 2*len(steps):
            continue
        k, dest = steps[stage//2]
        if stage % 2 == 0:
            if lifted(t, k):
                stage += 1
        elif free(t) and at(t, k, dest):
            stage += 1
            released = tick

    final = dict(steps)
    if task == "stop":
        final[second] = "home_"+second
    stable = {k: all(at(t, k, dest) and t["speed"][k] < 0.05 for t in log[-10:])
              for k, dest in final.items()}
    clear = all(free(t) and min(math.dist(t["hand"], p) for p in t["objects"].values()) > 0.065
                for t in log[-10:])
    dropped = any(p[2] < Z-0.05 for t in log for p in t["objects"].values())
    order = not premature and lifts[:2] == [first, second]
    if task == "stop":
        # The first release and retreat take 57 control steps. The follow-up requests no motion.
        order = (lifts == [first] and not any(any(t["touch"][second]) for t in log) and
                 all(free(t) and at(t, first, "base") and at(t, second, "home_"+second)
                     and math.dist(t["hand"], log[56]["hand"]) <= .015 for t in log[57:]))
    return dict(strict=bool(stage == 2*len(steps) and all(stable.values()) and clear and order and not dropped),
                stages=stage, required=2*len(steps), order=order, first=bool(lifts and lifts[0] == first),
                lifted=len(set(lifts)), lifts=lifts, stable=sum(stable.values()), clear=clear,
                last_release=released, dropped=dropped, used=trace["used"])
