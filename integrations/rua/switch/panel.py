"""Two different second panels after identical initial observations. Pure Python task logic."""

import itertools
from random import Random

from ..report import require
from .calibration import checked
from .signals import APPROACH, HOLDS, TICK, windows

DEV = tuple(range(40448, 40464))
TEST = tuple(range(40608, 40640))
CHOICES = (0, 1)
RED, BLUE = "red", "blue"
CHANGE = 6000
OFF = 12000
DARK = ("off", "off")


def assignment(seed, branch):
    require(branch in CHOICES, "Wrong light branch")
    section, j = divmod(seed, 16)
    factors = list(itertools.product((0, 1), repeat=4))
    Random(section).shuffle(factors)
    a, b, invert, zh = factors[j]
    c = a ^ b ^ zh ^ (section % 2) ^ branch
    d = b ^ invert ^ branch
    colors = tuple((RED, BLUE)[i] for i in (a, b, c, d))
    mapping = dict(zip((RED, BLUE), HOLDS[::-1] if invert else HOLDS))
    return colors, mapping, zh


def lights(seed, branch, tick, vision):
    require(vision in ("live", "stale", "gray"), "Unknown camera condition")
    colors, _, _ = assignment(seed, branch)
    if tick*TICK >= OFF or vision == "gray":
        return DARK
    return colors[:2] if tick*TICK < CHANGE or vision == "stale" else colors[2:]


def hidden(tick, vision):
    return vision == "gray" or tick*TICK >= OFF


def instruction(seed, *, channels=None):
    _, mapping, zh = assignment(seed, 0)
    red, blue = mapping[RED], mapping[BLUE]
    order = "每屏按从左到右的顺序按两次。" if zh else "Read each panel left to right, two presses per panel. "
    if channels is not None:
        first, second = channels
        names = {"left": "左", "right": "右"}
        order = (f"每屏按两次，第一次读{names[first]}灯，第二次读{names[second]}灯。" if zh else
                 f"On each panel press twice. Read the {first} light first and the {second} light second. ")
    if zh:
        return (f"按压 lever 四次。每次红灯按住 {red} 毫秒，蓝灯按住 {blue} 毫秒。"
                f"{order}6000 毫秒时显示第二屏，12000 毫秒时熄灯。"
                "第二屏要重新读图。最后保持松开，等到 20000 毫秒。")
    return (f"Press lever four times. Hold for {red} ms for each red light and {blue} ms for each blue light. "
            f"{order}Read the new image when the second panel "
            "appears at 6000 ms. Lights go off at 12000 ms. Finish released and wait until 20000 ms.")


def goals(seed, branch, *, channels=None):
    colors, mapping, _ = assignment(seed, branch)
    if channels is not None:
        pos = dict(left=0, right=1)
        colors = [colors[offset+pos[k]] for offset in (0, 2) for k in channels]
    return [mapping[c] for c in colors]


def outcome(seed, branch, trace, *, channels=None):
    return grade(trace, goals(seed, branch, channels=channels))


def grade(trace, goals):
    detail = checked(trace, goals)
    intervals = windows(trace["lever_rad"])
    start = [a*TICK for a, _ in intervals]
    elapsed = len(intervals) == 4 and start[1] < CHANGE <= start[2] and start[3] < OFF+APPROACH+400
    durations = detail["measured_ms"]
    labels = [min(HOLDS, key=lambda h: abs(t-h)) for t in durations]
    return dict(detail, first=labels[:2] == goals[:2], second=labels[2:] == goals[2:], starts_ms=start,
                in_window=elapsed, strict=bool(detail["strict"] and elapsed))
