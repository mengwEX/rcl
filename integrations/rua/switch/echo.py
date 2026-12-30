"""Two timed presses depend on lamps observed on different sides of an earlier action."""

import json
from itertools import product
from random import Random

from rcl import memory
from rcl.compact import catalog

from ..report import require
from . import guides, panel
from .signals import HOLDS, TICK

DEV = tuple(range(43520, 43536))
TEST = tuple(range(43648, 43664))
CHOICES = tuple(range(4))
METHODS = ("forget", "timeline", "channels")
COPIES = dict(copy_current="forget", copy_timeline="timeline", copy_channels="channels",
              reverse_channels="channels")
ALL = METHODS+tuple(COPIES)
SIDES = ("left", "right")
VISIONS = ("live", "hide_past", "hide_present")
START = """Operate a humanoid in compact RCL. This is the first panel.
Issue ONLY the first two fixed presses requested by the user, together in one call.
The lamps are observations for later. Do not translate any colors yet.
Replace the two placeholders with bare millisecond integers. No wait, title or other text."""
COMBINE = """Operate a humanoid in compact RCL. This is the second panel.
Issue ONLY the two remaining presses together in one call.
Use the user's color mapping and the requested side of each panel. Read each pair left to right.
Replace the two placeholders with bare millisecond integers. No wait, title or other text."""
PICK = """Operate a humanoid. Copy exactly ONE complete command from available_calls.
Start with left.hand.press_ms and return only that one line. Both arguments are durations in milliseconds.
Check their order. Do not return a row number or an explanation."""


def assignment(seed, branch):
    require(branch in CHOICES, "Wrong four-way continuation")
    block, pos = divmod(seed, 16)
    factors = list(product((0, 1), repeat=4))
    Random(block).shuffle(factors)
    earlier, later, invert, zh = factors[pos]
    colors = panel.RED, panel.BLUE
    # At each reset vary one earlier reading and one current reading independently.
    # Distractors stay fixed and cannot signal which of the four outcomes to choose.
    first = [colors[later ^ zh ^ (block % 2)]]*2
    now = [colors[earlier ^ invert ^ ((block//2) % 2)]]*2
    first[earlier] = colors[branch//2]
    now[later] = colors[branch % 2]
    mapping = dict(zip(colors, HOLDS[::-1] if invert else HOLDS))
    return tuple(first), tuple(now), earlier, later, mapping, zh


def hidden(tick, vision):
    require(vision in VISIONS, "Unexpected view")
    return tick*TICK >= panel.OFF or (vision == "hide_past" and tick*TICK < panel.CHANGE) or (
        vision == "hide_present" and tick*TICK >= panel.CHANGE)


def lights(seed, branch, tick, vision):
    if hidden(tick, vision):
        return panel.DARK
    first, now, *_ = assignment(seed, branch)
    return first if tick*TICK < panel.CHANGE else now


def instruction(seed, *, prefix=HOLDS):
    _, _, a, b, mapping, zh = assignment(seed, 0)
    red, blue = mapping[panel.RED], mapping[panel.BLUE]
    p, q = prefix
    if zh:
        return (f"记住第一屏的灯色。先按 lever 两次，固定为 {p} 毫秒、{q} 毫秒。"
                f"6000 毫秒后换屏。第三次用第一屏的{'左右'[a]}灯，第四次用第二屏的{'左右'[b]}灯。"
                f"后两次红灯按 {red} 毫秒，蓝灯按 {blue} 毫秒。最后松开，等到 20000 毫秒。")
    return (f"Remember the first panel. Press lever twice for fixed durations of {p} ms and {q} ms in order. "
            f"The display changes at 6000 ms. For the third press use the {SIDES[a]} lamp from the first panel. "
            f"For the fourth use the {SIDES[b]} lamp from the second panel. For these last two presses "
            f"hold {red} ms for red and {blue} ms for blue. Release and wait until 20000 ms.")


def goals(seed, branch):
    old, now, a, b, lookup, _ = assignment(seed, branch)
    return [*HOLDS, lookup[old[a]], lookup[now[b]]]


def outcome(seed, branch, trace):
    return panel.grade(trace, goals(seed, branch))


def register(tree, sample):
    values = {k: v if v != "unknown" else None for k, v in zip(SIDES, guides.readings(sample))}
    return memory.channels(tree, values, rgb=sample["rgb"])


def prompt(tree, text, history, method, sample, previous):
    """No seed, branch, assignment or desired action is available at the operator boundary."""
    scene = tree["scene"]
    elapsed = scene["tick"]*scene["tick_ms"]
    if elapsed >= panel.OFF:
        return guides.COPY, "wait_remaining()"
    require(method in ALL, "Unexpected guide")
    context = COPIES.get(method, method)
    current = register(tree, sample)
    now = current.public()["channels"]
    inputs = dict(request=text, elapsed_ms=elapsed, previous=history)
    if elapsed < panel.CHANGE:
        role = START
        inputs.update(lights_left_to_right=list(now.values()))
    else:
        role = COMBINE
        scans = [register(t["tree"], t["light_sample"]) for t in previous]
        readings = memory.recall(scans, tree)
        if context == "channels":
            inputs.update(past_panels=[dict(age_ms=s["age_ms"], **s["channels"]) for s in readings],
                          current_panel=now)
        else:
            if context == "timeline":
                inputs.update(past_panels=[dict(age_ms=s["age_ms"], lights_left_to_right=list(s["channels"].values()))
                                           for s in readings])
            inputs.update(lights_left_to_right=list(now.values()))
    cap = catalog(tree)["calls"]["left.hand.press_ms"]
    if method in COPIES:
        role = PICK+"\n"+("First panel. Choose the first two fixed presses in the user's request. "
                         "The lights are for later." if elapsed < panel.CHANGE else
                         "Second panel. The fixed presses are complete. Use the earlier side requested "
                         "for press three and the current side requested for press four. "
                         "Read each pair left to right. Follow the color mapping.")
        inputs["available_calls"] = choices(cap, method == "reverse_channels")
    else:
        inputs.update(signature="left.hand.press_ms(lever,first,second)", duration_options_ms=cap["holds_ms"])
    return role, json.dumps(inputs, ensure_ascii=False, separators=(",", ":"))


def choices(cap, reverse=False):
    """Enumerate device-supported pairs in Cartesian order. No user or frame input."""
    require(cap.get("max_presses", 1) >= 2, "Two-press capacity required")
    calls = [f"left.hand.press_ms({point},{a},{b})"
             for point in cap["refs"] for a, b in product(cap["holds_ms"], repeat=2)]
    return calls[::-1] if reverse else calls
