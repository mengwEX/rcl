"""An independent changing-sign task on HumanoidBench terrain. No stock Maze reward."""

import math
from collections import Counter
from random import Random

from ..report import require

# World XY in metres. Pelvis starts near the origin and reaches a three-way junction after 12 s.
POINTS = ((3., 0.), (3., 3.), (0., 3.), (3., 6.), (6., 3.))
EXITS = ("west", "north", "east")
COLORS = ("red", "blue", "green", "yellow", "pink")
ZH = dict(zip(COLORS, "红蓝绿黄粉"))
CHANGE = 600
END = 1000
TICK = 20


def signs(seed):
    """Return the visible identities and initial colors. All three variants share these."""
    random = Random(seed)
    ids = random.sample("abcde", 5)
    colors = random.sample(COLORS, 5)
    return ids, dict(zip(ids, colors))


def exit_index(seed, variant):
    """For scoring only. The operator never receives the seed or variant."""
    return 2+(seed//2+variant) % 3


def lights(seed, variant, tick):
    ids, initial = signs(seed)
    if tick >= CHANGE:
        a, b = (ids[exit_index(seed, v)] for v in (0, variant))
        initial[a], initial[b] = initial[b], initial[a]
    return initial


def request(seed):
    ids, initial = signs(seed)
    colors = [initial[ids[i]] for i in (0, 1, exit_index(seed, 0))]
    if seed % 2:
        return ("按"+"、".join(ZH[c]+"色" for c in colors)+"的顺序走到三个路标。每段 6 秒。"
                "第 12 秒路标可能变色，最后一段按当时的颜色走。不要碰墙，在终点留到计时结束。")
    return ("Walk to the "+", then the ".join(colors)+" sign in order. Allow 6 s per leg. "
            "The signs may change color at 12 s. Use the color visible then for the last leg. "
            "Avoid the walls. Stay at the last sign until time expires.")


def color(rgb):
    """Classify high-saturation primary and two-channel patches. Gray remains unregistered."""
    r, g, b = rgb
    if r-max(g, b) >= 80:
        return "red"
    if b-max(r, g) >= 80:
        return "blue"
    if g-max(r, b) >= 70:
        return "green"
    if min(r, g)-b >= 80:
        return "yellow"
    if min(r, b)-g >= 80:
        return "pink"


def observed(samples):
    result = {}
    for k, values in samples.items():
        require(len(values) == 8 and all(len(p) == 3 and all(type(n) is int and 0 <= n <= 255 for n in p)
                                        for p in values), "Invalid lamp samples")
        tally = Counter(map(color, values))
        name, n = tally.most_common(1)[0]
        if name and n >= 6:
            result[k] = [name]
    return result


def nearest(xy, radius):
    if xy is None:
        return None
    i = min(range(len(POINTS)), key=lambda k: math.dist(xy, POINTS[k]))
    return i if math.dist(xy, POINTS[i]) <= radius else None


def score(outcome, destination):
    """Use physical positions at the three deadlines and every one of the final 50 ticks."""
    ticks = {s["tick"]: s["xy"] for s in outcome["samples"]}
    actual = [nearest(ticks.get(t), .35) for t in (300, 600, 900)]
    prefix = actual[:2] == [0, 1]
    final = actual[2] == destination
    full = (outcome["ticks"] == END and outcome["truncated"] and not outcome["terminated"])
    held = full and len(outcome["last"]) == 50 and all(nearest(p, .4) == destination for p in outcome["last"])
    return dict(stations=actual, prefix=prefix, exit=final, held=held,
                strict=bool(prefix and final and held and not outcome["wall_ticks"]))
