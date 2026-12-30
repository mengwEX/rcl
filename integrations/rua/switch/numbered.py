"""Counterbalance the first pair and ask RUA to fill two named fields on one measured switch."""

import json

from rcl import holds
from rcl.language import RCLError

from . import echo, panel
from .signals import HOLDS, TICK

FORM = ("slots_current", "slots_memory")
METHODS = ("listed", "signature", *FORM)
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


def prompt(tree, text, history, method, sample, previous):
    elapsed = tree["scene"]["tick"]*TICK
    if method == "listed" or elapsed >= panel.OFF:
        return echo.prompt(tree, text, history, "copy_channels", sample, previous)
    _, user = echo.prompt(tree, text, history, CONTEXT[method], sample, previous)
    fields = json.loads(user)
    if method in FORM:
        del fields["signature"], fields["duration_options_ms"]
        fields["switch_form"] = form(tree).public()
    role = "\n".join([ROLE, START if elapsed < panel.CHANGE else NEXT, LINES if method in FORM else CALL])
    return role, json.dumps(fields, ensure_ascii=False, separators=(",", ":"))


def bind(tree, method, raw):
    """Unscoped input stays unchanged. Inside a form, never fall back to a different grammar."""
    if method not in FORM or tree["scene"]["tick"]*TICK >= panel.OFF:
        return raw, None, {}
    scope = form(tree)
    try:
        source = scope.bind(raw, tree)
    except RCLError as exc:
        return None, dict(status="rejected", error=exc.detail), dict(form=scope.public(), bound=None)
    return source, None, dict(form=scope.public(), bound=source)
