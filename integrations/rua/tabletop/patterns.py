"""Display all measured examples together. Only RUA decides which one, if any, to invoke."""

from rcl import macro

from ..report import require
from ..rsi import read_json
from . import lessons
from .naming import NAMES

CALLS = ("anonymous", "named", "reordered")
METHODS = ("titles", *CALLS)


def library(method):
    items = read_json(lessons.LIBRARY)
    names = read_json(NAMES)
    require(len(names) == len(set(names)) == len(items), "Missing or duplicate program names")
    if method == "anonymous":
        names = ["pattern"+str(i+1) for i in range(len(items))]
    entries = list(zip(names, items))
    if method == "reordered":
        entries.reverse()
    return dict(entries)


def guide(base, method):
    labeled = library(method)
    if method == "titles":
        text = lessons.guide(base, "per_move")
        prefix, example = text.split("\ntool.transfer(", 1)
        bodies = ("tool.transfer("+example).split("\n\n")
        require(len(bodies) == len(labeled), "Unexpected example format")
        return prefix+"\n"+"\n\n".join(f"{name}\n{body}" for name, body in zip(labeled, bodies))
    text = """Operate the gripper using a library of previously successful RCL programs.
Read the user's request. Pick ONE pattern. Use current IDs and the order and colors requested by the user.
Write the complete tool.apply call and wait_remaining() on a separate line. No other text.
Keep the pattern name. Replace x and y with different actual cube IDs, first pickup then second pickup.
Replace r, s and temp with actual target IDs. temp is a temporary location.
In the explanation, on(x) follows x and start_x means the target occupied by x before the program.
The same rules apply to y. Each move includes lift, carry, release and retreat.
Write only the arguments in the selected signature. Do not write the explanation.
If finished, write only wait_remaining(). Available signatures and the moves they execute"""
    for name, spec in labeled.items():
        form = macro.pattern(spec)
        moves = ", then ".join(f"{x} to {y}" for x, y in zip(form.order, form.targets))
        text += "\n"+form.signature("tool", name)+" moves "+moves
    return text


def bind(source, tree, method):
    return macro.bind(source, tree, library=library(method))


def dispatch(raw, tree, slots, request, method):
    return macro.dispatch(raw, tree, slots, request, library=library(method))
