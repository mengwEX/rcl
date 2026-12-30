"""Synthetic tasks and scoring. The operator receives only instruction(), RGB and RCL."""

import math
import random
from copy import deepcopy

from .workcell import CURL_EPS, HEIGHT, PALETTE, POSE_EPS, SIDES

FAMILIES = ("single", "pair", "offset", "changed")


class Trial:
    """A calibrated overhead inspection test. Positions refer to the origin of link6."""

    def __init__(self, seed):
        rng = random.Random(seed)
        self.family = FAMILIES[seed % len(FAMILIES)]
        self.seed = seed
        names = list("abcd")
        hues = list(PALETTE)
        rng.shuffle(names)
        rng.shuffle(hues)
        self.colors = dict(zip(names, hues))
        self.points = {name: [(x+rng.randrange(-9, 10))/1000, rng.randint(-46, -23)/1000, HEIGHT]
                       for name, x in zip(names, [-390, -210, 210, 390])}
        sides = list(SIDES) if self.family == "pair" else [rng.choice(SIDES)]
        self.targets = {}
        self.shifted = False
        for side in sides:
            i = 2*SIDES.index(side)
            name = rng.choice(names[i:i+2])
            offset = [0, 0, 0]
            if self.family == "offset":
                offset = [rng.choice([-35, -25, 25, 35]), rng.choice([-40, -30, 30, 40]),
                          rng.choice([-25, 25])]
            self.targets[side] = dict(ref=name, offset_mm=offset, percent=rng.choice([0, 20, 40, 60, 80, 100]))
        self.first = deepcopy(self.points)

    def instruction(self):
        objective = []
        for side, target in self.targets.items():
            color = self.colors[target["ref"]]
            if self.family == "offset":
                goal = (f"the {color} marker's inspection point plus a world XYZ offset of "
                        f"{target['offset_mm']} mm")
            else:
                goal = f"the {color} marker's inspection point"
            objective.append(f"Place the {side} tool at {goal}. Set the {side} gripper to "
                             f"{target['percent']}% closed.")
        if self.family == "changed":
            objective.append("The marker will move once after your first motion. Follow it to its new location.")
        objective.append("Leave other parts unchanged.")
        return " ".join(objective)

    def after(self, bench, dispatched):
        if self.family == "changed" and dispatched and not self.shifted:
            (target,) = self.targets.values()
            p = self.points[target["ref"]]
            # A single, bounded exogenous change, with no dependency on the agent's choice.
            p[0] = round(p[0] + (0.052 if abs(p[0]) > 0.3 else -0.052) * (1 if p[0] < 0 else -1), 3)
            p[1] = round(p[1]+0.045, 3)
            self.shifted = True
            bench.place(self.points, self.colors)

    def measure(self, before, now):
        results = {}
        for side in SIDES:
            goal = before[side]["position_m"]
            fraction = before[side]["fraction"]
            if side in self.targets:
                t = self.targets[side]
                goal = [x+d/1000 for x, d in zip(self.points[t["ref"]], t["offset_mm"])]
                fraction = t["percent"]/100
            err = math.dist(now[side]["position_m"], goal)
            grip = abs(now[side]["fraction"]-fraction)
            results[side] = dict(mm=err*1000, pp=grip*100, ok=err <= POSE_EPS and grip <= CURL_EPS)
        return dict(passed=all(v["ok"] for v in results.values()) and
                    (self.family != "changed" or self.shifted), errors=results)
