"""One observable decision per reply. Menus contain no goal, score, next phase or demonstration."""

import json
import math

from rcl import references, selection

from ..operator import mm

METHODS = ("literal", "indexed", "reverse")
SYSTEM = """You are operating a robot gripper. Choose the next single action for the user's request.
Each row is an alternative. A transfer moves one cube to the target, releases and withdraws the open jaws.
The robot will give you a fresh view and new options after a transfer. IDs refer only to the current menu.
The at list contains the locations near a cube. A target above a cube follows that cube if it moves.
A wait holds the current state to the end. Pick the wait when done.
Answer in exactly one line without quotes, explanation or formatting."""
LITERAL = "Copy only the exact source of the one row you choose."
INDEXED = "Write select(n) replacing n with the ID number of the one row you choose."


def menu(tree, slots, method):
    return selection.transfers(tree, "tool", slots=slots, reverse=method == "reverse")


def prompt(tree, text, history, slots, method):
    options = menu(tree, slots, method).rows()
    scene = tree["scene"]
    points = scene["objects"]
    node = next(n for n in tree["nodes"] if n["path"] == "tool")
    radius = node["handling"]["capture_m"]
    cubes, targets = {}, {}
    for name, obj in sorted(points.items()):
        pos = obj["position_m"]
        item = dict(xyz_mm=mm(pos))
        if "tags" in obj:
            item["tags"] = obj["tags"]
        if obj["role"] == "target":
            above = references.vertical(obj)
            if above:
                item["above"] = above
            targets[name] = item
        else:
            item["at"] = sorted(k for k, point in points.items() if point["role"] == "target"
                                and math.dist(pos, point["position_m"]) <= radius)
            cubes[name] = item
    previous = [dict(source=h.get("bound", h["program"]), status=h["status"], error=h["error"]) for h in history]
    data = dict(instruction=text, cubes=cubes, targets=targets, remaining_ms=scene["remaining_ms"],
                previous=previous, current_menu=options)
    role = SYSTEM+"\n"+(LITERAL if method == "literal" else INDEXED)
    return role, json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def flow(raw, tree, slots, method, index):
    return menu(tree, slots, method).dispatch(raw, tree, slots, f"rua-{index}", literal=method == "literal")
