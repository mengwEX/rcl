"""Counterbalance the first pair and ask RUA to fill two named fields on one measured switch."""

import json

from rcl import channel_holds, holds
from rcl.language import RCLError

from .. import reconsider
from . import echo, panel
from .signals import HOLDS, TICK

FORM = ("slots_current", "slots_memory")
METHODS = ("listed", "signature", *FORM)
ROWS = ("map_rows", "map_rows_back")
FRAMES = ("per_frame", "per_frame_back")
MAPS = ("slot_map", *ROWS, *FRAMES, *reconsider.ALL)
TURN_LIMIT = 7
ALL = METHODS+MAPS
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
PICK_ROWS = """The two fixed presses are complete. Program the two remaining presses.
Copy ONE string from each array in line_choices, in order, without quotes.
For 1 select the side of the first panel requested for press three.
For 2 select the side of the second panel requested for press four.
For red and blue select the user's hold durations for the last two presses.
Return exactly four lines, two fields per line. No numbers after selectors. No comments or Markdown."""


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


def mapping(tree, sample, previous, method=None):
    first = previous[0]
    scans = dict(first=echo.register(first["tree"], first["light_sample"]), second=echo.register(tree, sample))
    schedule = ("first", "second") if method in FRAMES else None
    return channel_holds.offer(tree, PATH, "lever", 2, scans, (panel.RED, panel.BLUE),
                               frames_by_position=schedule)


def describe(scope, method):
    form = scope.public()
    if method in ROWS+FRAMES:
        options = scope.line_choices()
        form["line_choices"] = [row[::-1] for row in options] if method.endswith("_back") else options
    return form


def correction(tree, previous, scope, method):
    if method not in reconsider.ALL:
        return None
    return reconsider.offer(tree, previous, TURN_LIMIT-len(previous), scope.line_choices(), method)


def prompt(tree, text, history, method, sample, previous):
    elapsed = tree["scene"]["tick"]*TICK
    if method == "listed" or elapsed >= panel.OFF:
        return echo.prompt(tree, text, history, "copy_channels", sample, previous)
    if method in MAPS:
        if elapsed >= panel.CHANGE:
            scope = mapping(tree, sample, previous, method)
            fields = dict(request=text, elapsed_ms=elapsed, previous=history, switch_form=describe(scope, method))
            role = PICK_ROWS if method in ROWS+FRAMES else LOOKUP
            offer = correction(tree, previous, scope, method)
            if offer is not None:
                hint, fields["fields"] = reconsider.present(offer, method)
                role = "\n".join([hint, NEXT, "The fields specify the two selectors, then the red and blue times."])
            return role, json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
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
    elapsed = tree["scene"]["tick"]*TICK if method in FORM+MAPS else None
    if elapsed is None or elapsed >= panel.OFF:
        return raw, None, {}
    linked = method in MAPS and elapsed >= panel.CHANGE
    scope = mapping(tree, sample, previous, method) if linked else form(tree)
    offered = describe(scope, method) if linked else scope.public()
    if linked:
        offered["sources"] = scope.sources()
    try:
        if linked and (offer := correction(tree, previous, scope, method)) is not None:
            literal = reconsider.literal(method)
            offered["repair_fields"] = offer.rows(literal=literal)
            raw = offer.bind(raw, tree, slots=TURN_LIMIT-len(previous), literal=literal)
            offered["repair_source"] = raw
        source = scope.bind(raw, tree)
    except RCLError as exc:
        return None, dict(status="rejected", error=exc.detail), dict(form=offered, bound=None)
    return source, None, dict(form=offered, bound=source)
