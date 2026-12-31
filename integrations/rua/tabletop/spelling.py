"""Only offer executable one-line programs. Show the same alternatives for every request."""

import json

from rcl import macro, script
from rcl.language import RCLError, check_source

from .. import reconsider
from ..report import require
from ..rsi import read_json
from . import patterns, relations

METHODS = ("sources", "consistent", "all_tags", "semantic", "opposite")
BY_ID = {"same_ids": "semantic", "same_ids_back": "opposite"}
FILTERED = ("consistent", "semantic", "opposite")
ALIASED = ("all_tags", "semantic", "opposite")
MEANING = """Choose the program that satisfies the entire instruction. Check which cube goes first.
stack takes the bottom cube, top cube and pad.
transfer takes the first cube, second cube, first destination and second destination.
swap takes the first cube, second cube and temporary pad.
Each move picks up, carries, releases and retreats. You will receive a new view after the program.
After completing the requested moves, select the wait to finish the clock."""
ROLE = "Operate the robot by copying exactly ONE complete line from available_calls and nothing else.\n"+MEANING
ALIAS = """An @color in a cube argument selects that cube. In a pad argument it selects a pad of that color."""
TIMER = "Copy the available wait call exactly. Return only that call."


def alias(points, key):
    tags = points[key].get("tags", [])
    if len(tags) != 1:
        return key
    tag = tags[0]
    same = [p for p in points.values() if p["role"] == points[key]["role"] and tag in p.get("tags", ())]
    return "@"+tag if len(same) == 1 else key


def preferred(points, spec, prefs, args):
    form = macro.pattern(spec)
    variables = dict(zip(form.objects, args))
    destinations = dict(zip(form.slots, args[len(form.objects):]))
    return all(relations.relation(points, destinations[slot], variables) == rel for slot, rel in prefs.items())


def offers(tree, slots, method):
    require(method in METHODS, "Unknown spelling")
    library = patterns.library("named")
    prefs = read_json(relations.PREFERENCES)
    menu = macro.menu(tree, "tool", slots=slots, library=library)
    points = tree["scene"]["objects"]
    available, suggested = {}, {}
    wait = []
    for item in menu.calls:
        if item == script.REST:
            wait.append(item)
            continue
        source, _ = item.splitlines()
        name, *args = macro.CALL.fullmatch(source)[2].split(",")
        shown = source
        if method in ALIASED:
            tokens = [name]+[alias(points, k) for k in args]
            shown = "tool.apply("+",".join(tokens)+")"
            require(macro.bind(shown, tree, library=library, tags=True) == macro.bind(source, tree, library=library),
                    "A tag must retain the exact literal meaning")
        available.setdefault(name, []).append(shown)
        if method in FILTERED and preferred(points, library[name], prefs[name], args):
            suggested.setdefault(name, []).append(shown)
    # Missing evidence cannot suppress an entire family. No instruction has been inspected.
    programs = [source for name, items in available.items() for source in suggested.get(name, items)]
    require(len(programs) == len(set(programs)), "Distinct choices must stay addressable")
    if method == "opposite":
        programs.reverse()
    return programs+wait


def prompt(tree, text, history, slots, method):
    method = BY_ID.get(method, method)
    calls = offers(tree, slots, method)
    if calls == [script.REST]:
        return TIMER, script.REST
    role = ROLE+("\n"+ALIAS if method in ALIASED else "")
    data = dict(instruction=text, points=tree["scene"]["objects"], previous=history, available_calls=calls)
    return role, json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def correction(tree, prior, slots, method):
    if not prior or prior[-1]["result"].get("status") != "rejected":
        return None
    return reconsider.offer(tree, prior, slots, [offers(tree, slots, "semantic")], method)


def revise_prompt(tree, text, history, slots, method, prior):
    form = correction(tree, prior, slots, method)
    if form is None:
        return prompt(tree, text, history, slots, "semantic")
    hint, fields = reconsider.present(form, method)
    data = dict(instruction=text, points=tree["scene"]["objects"], previous=history, fields=fields)
    role = "\n".join([hint, MEANING, ALIAS])
    return role, json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def revise_flow(raw, tree, slots, method, index, prior):
    form = correction(tree, prior, slots, method)
    if form is None:
        return (yield from flow(raw, tree, slots, "semantic", index))
    literal = reconsider.literal(method)
    details = dict(repair_fields=form.rows(literal=literal))
    try:
        selected = form.bind(raw, tree, slots=slots, literal=literal)
    except RCLError as exc:
        return dict(status="rejected", error=exc.detail, preview=None, legs=[], **details)
    result = yield from flow(selected, tree, slots, "semantic", index)
    return dict(result, repair_source=selected, **details)


def flow(raw, tree, slots, method, index):
    base = BY_ID.get(method, method)
    matched = None
    try:
        check_source(raw)
        calls = offers(tree, slots, base)
        if raw.strip() not in calls:
            if method in BY_ID:
                library = patterns.library("named")
                menu = macro.alias_menu(tree, calls, slots=slots, library=library)
                try:
                    _, matched = menu.bind(raw, tree, slots=slots, library=library)
                except RCLError:
                    pass  # Preserve the original rejection and model feedback.
            if matched is None:
                raise RCLError("NO_CHOICE", "Copy one available call exactly")
    except RCLError as exc:
        return dict(status="rejected", error=exc.detail, preview=None, legs=[])
    result = yield from macro.dispatch(matched or raw, tree, slots, f"rua-{index}", library=patterns.library("named"),
                                       tags=base in ALIASED)
    if matched is not None:
        result["matched_call"] = matched
    return result
