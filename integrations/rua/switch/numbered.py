"""Counterbalance the first pair and ask RUA to fill two named fields on one measured switch."""

import json

from rcl import channel_holds, holds
from rcl.language import RCLError

from . import echo, panel
from .signals import HOLDS, TICK

FORM = ("slots_current", "slots_memory")
METHODS = ("listed", "signature", *FORM)
ALL = METHODS+("slot_map",)
CONTEXT = dict(listed="channels", signature="channels", slots_current="forget", slots_memory="channels")
TEST = tuple(range(45120, 45136))
lights, hidden = echo.lights, echo.hidden
PATH = "left.hand.press_ms"
ROLE = """Operate a robot switch. Each reply commands two presses in order, each followed by release.
Use the exact hold durations in milliseconds. No extra text, wait or Markdown."""
START = """FIRST pair. Use the two fixed durations in the instruction in their given order.
Save the lamps for later. They have no effect on this pair."""
NEXT = """SECOND pair. Press three corresponds to the requested side of the earlier panel.
Press four corresponds to the requested side of the current panel. Use the user's color mapping."""
LINES = """Fill the switch form. Return two lines of numbers only. Each line contains the position,
one space, then the hold duration. Start with 1 on the first line, then 2 on the second."""
CALL = """Return one line of RCL beginning with left.hand.press_ms(lever,
Replace first and second in the signature with bare hold durations and close the parenthesis."""
LOOKUP = """The first pair is complete. Program the remaining two presses with four lines.
Line 1: write 1 and the first panel selector requested for press three.
Line 2: write 2 and the second panel selector requested for press four.
Line 3: write red and the user's hold duration for red.
Line 4: write blue and the user's hold duration for blue.
Separate the two fields on each line by one space. Copy selector names exactly, including the dot.
Write durations as bare integer milliseconds. The client will look up each selected reading.
Output only the four lines, with no Markdown or explanations."""


def prefix(seed):
    _, _, old, new, mapping, zh = echo.assignment(seed, 0)
    inverse = old ^ new ^ int(mapping[panel.RED] == HOLDS[1]) ^ zh
    return HOLDS[::-1] if inverse else HOLDS


def instruction(seed):
    return echo.instruction(seed, prefix=prefix(seed))


def goals(seed, branch):
    return [*prefix(seed), *echo.goals(seed, branch)[2:]]


def outcome(seed, branch, trace):
    return panel.grade(trace, goals(seed, branch))


def form(tree):
    return holds.offer(tree, PATH, "lever", 2)


def mapping(tree, sample, previous):
    first = previous[0]
    scans = dict(first=echo.register(first["tree"], first["light_sample"]), second=echo.register(tree, sample))
    return channel_holds.offer(tree, PATH, "lever", 2, scans, (panel.RED, panel.BLUE))


def prompt(tree, text, history, method, sample, previous):
    elapsed = tree["scene"]["tick"]*TICK
    if method == "listed" or elapsed >= panel.OFF:
        return echo.prompt(tree, text, history, "copy_channels", sample, previous)
    if method == "slot_map":
        if elapsed >= panel.CHANGE:
            fields = dict(request=text, elapsed_ms=elapsed, previous=history,
                          switch_form=mapping(tree, sample, previous).public())
            return LOOKUP, json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
        method = "slots_memory"
    _, user = echo.prompt(tree, text, history, CONTEXT[method], sample, previous)
    fields = json.loads(user)
    if method in FORM:
        del fields["signature"], fields["duration_options_ms"]
        fields["switch_form"] = form(tree).public()
    role = "\n".join([ROLE, START if elapsed < panel.CHANGE else NEXT, LINES if method in FORM else CALL])
    return role, json.dumps(fields, ensure_ascii=False, separators=(",", ":"))


def bind(tree, method, raw, sample=None, previous=()):
    """Unscoped input stays unchanged. Inside a form, never fall back to a different grammar."""
    elapsed = tree["scene"]["tick"]*TICK if method in FORM+("slot_map",) else None
    if elapsed is None or elapsed >= panel.OFF:
        return raw, None, {}
    linked = method == "slot_map" and elapsed >= panel.CHANGE
    scope = mapping(tree, sample, previous) if linked else form(tree)
    offered = scope.public()
    if linked:
        offered["sources"] = scope.sources()
    try:
        source = scope.bind(raw, tree)
    except RCLError as exc:
        return None, dict(status="rejected", error=exc.detail), dict(form=offered, bound=None)
    return source, None, dict(form=offered, bound=source)
