"""Enumerate the same complete bindings for every task on an observed scene."""

import json

from rcl import macro, script, transfer

from . import patterns

METHODS = ("forms", "described", "backwards")
ROLE = """Control the gripper. Select exactly ONE row that fulfills the user's entire request.
Reply only with the select(number) command copied from the row you choose.
Each program lifts and releases each load in order and then waits with the jaws open.
For stack the first cube is on the bottom. For swap the first cube visits the temporary pad.
For transfer the first cube visits the first target and the second cube visits the second.
Use the measured colors. Check which cube must move first. The number is valid only in this menu."""


def options(tree, slots, method):
    return macro.menu(tree, "tool", slots=slots, library=patterns.library("named"), reverse=method == "backwards")


def title(points, key):
    tags = points[key].get("tags", ())
    return key+" "+" ".join(tags) if tags else key


def display(row, points, describe):
    label = f'select({row["id"]})'
    text = row["source"].replace("\n", " then ")
    if describe and row["source"] != script.REST:
        steps = []
        for line in row["bound"].splitlines()[:-1]:
            source, target = transfer.CALL.fullmatch(line)[2].split(",")
            steps.append(title(points, source)+" to "+title(points, target))
        text += "   /   "+" then ".join(steps)
    return label+"   "+text


def prompt(tree, text, history, slots, method):
    choices = options(tree, slots, method)
    scene = tree["scene"]
    points = scene["objects"]
    catalog = [display(r, points, method != "forms") for r in choices.rows()]
    prior = [dict(program=h.get("bound", h["program"]), status=h["status"], error=h["error"]) for h in history]
    data = dict(instruction=text, points=points, remaining_ms=scene["remaining_ms"], previous=prior,
                current_menu=catalog)
    return ROLE, json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def flow(raw, tree, slots, method, index):
    choices = options(tree, slots, method)
    return choices.dispatch(raw, tree, slots, f"rua-{index}", library=patterns.library("named"))
