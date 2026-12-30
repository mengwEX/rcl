"""Present the same program rows, independently varying word choice, argument count and row order."""

import json

from rcl import macro, script, shortcuts
from rcl.language import RCLError, check_source

from ..report import require
from ..rsi import read_json
from . import patterns, purpose, spelling

PAIRED = (("semantic", "opposite"), ("renamed", "renamed_back"),
          ("short", "short_back"), ("revised", "revised_back"))
METHODS = tuple(k for pair in PAIRED[1:] for k in pair)
REVIEWED = PAIRED[1]+PAIRED[3]
BRIEF = PAIRED[2]+PAIRED[3]
BACK = tuple(pair[1] for pair in PAIRED)
SHORT = """Each choose call is one complete program. Its first argument is the verb.
Its second argument is which cube moves first. Any missing arguments are fixed for that line.
Never add arguments to a displayed line."""


def vocabulary(method):
    lib = patterns.library("named")
    labels = read_json(purpose.VERBS) if method in REVIEWED else {k: k for k in lib}
    require(labels.keys() == lib.keys() and len(set(labels.values())) == len(lib), "Invalid revision")
    return labels, {labels[k]: spec for k, spec in lib.items()}


def options(tree, slots, method):
    """Keep the original ordering across vocabulary changes. No instruction is consulted."""
    require(method in METHODS, "Unknown program guide")
    labels, library = vocabulary(method)
    rows = spelling.offers(tree, slots, "opposite" if method in BACK else "semantic")
    programs = []
    for source in rows:
        if source == script.REST:
            programs.append(source)
            continue
        call = macro.CALL.fullmatch(source)
        name, args = call[2].split(",", 1)
        programs.append(f"{call[1]}.apply({labels[name]},{args})")
    if method in BRIEF:
        menu = shortcuts.offer(tree, "tool", programs, slots=slots, library=library, tags=True)
        return library, menu.calls, menu
    return library, tuple(programs), None


def prompt(tree, text, history, slots, method):
    _, calls, _ = options(tree, slots, method)
    if calls == (script.REST,):
        return spelling.TIMER, script.REST
    role = spelling.ROLE+"\n"+spelling.ALIAS
    if method in REVIEWED:
        labels, _ = vocabulary(method)
        for old, new in labels.items():
            role = role.replace("\n"+old+" takes ", "\n"+new+" takes ")
    if method in BRIEF:
        role += "\n"+SHORT
    data = dict(instruction=text, points=tree["scene"]["objects"], previous=history, available_calls=calls)
    return role, json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def flow(raw, tree, slots, method, index):
    library, calls, menu = options(tree, slots, method)
    if menu is not None:
        return (yield from menu.dispatch(raw, tree, slots, f"rua-{index}", library=library))
    try:
        check_source(raw)
        if raw.strip() not in calls:
            raise RCLError("NO_CHOICE", "Copy one available call exactly")
    except RCLError as exc:
        return dict(status="rejected", error=exc.detail, preview=None, legs=[])
    return (yield from macro.dispatch(raw, tree, slots, f"rua-{index}", library=library, tags=True))


def verify(tree, slots, method, original):
    """The auditor checks every offered program, including unchosen alternatives."""
    library, calls, menu = options(tree, slots, method)
    expanded = menu.expansions if menu else tuple(macro.bind(line, tree, library=library, tags=True) for line in calls)
    target = original[:-1][::-1]+original[-1:] if method in BACK else original
    require(expanded == target and calls[-1] == script.REST and len(set(calls)) == len(target),
            "The new spelling changed available motions or their order")
