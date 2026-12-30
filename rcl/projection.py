"""Read-only point projection for a complete handling script. Never dispatches a movement."""

import math

from . import references, script, transfer


def project(source, tree, *, slots=script.MAX_SLOTS, tags=False):
    """Assume perfect placement, fixed scene points and no uncommanded motion.

    This client inspection has no task specification. The sequence may have the wrong goal,
    lack physical support or be impossible to execute. Always remeasure before each dispatch.
    """
    bound = references.bind(source, tree, tags=tags)
    program = script.prepare(bound, tree, slots=slots)
    preview = program.preview()
    targets = tree["scene"]["objects"]
    positions = {k: list(obj["position_m"]) for k, obj in targets.items() if obj["role"] == "object"}
    result = dict(snapshot=tree["snapshot"], bound=bound, preview=preview, moves=[], projected_m=None)
    if not program.tool:
        result["projected_m"] = positions
        return result
    node = next(n for n in tree["nodes"] if n["path"] == program.tool)
    radius = node["handling"]["capture_m"]

    def point(key):
        target = targets[key]
        anchor = target.get("anchor")
        if not anchor:
            return list(target["position_m"])
        parent = positions[anchor["object"]]
        return [x+offset for x, offset in zip(parent, anchor["offset_m"])]

    def near(xyz):
        return sorted(k for k, obj in targets.items()
                      if obj["role"] == "target" and math.dist(xyz, point(k)) <= radius)

    for part in program.parts:
        move = transfer.CALL.fullmatch(part)
        if not move:
            continue
        name, goal = move[2].split(",")
        origin, destination = positions[name], point(goal)
        occupants = sorted(k for k, xyz in positions.items() if k != name and math.dist(xyz, destination) <= radius)
        step = dict(object=name, target=goal, from_m=origin, to_m=destination, near_before=near(origin),
                    occupied_by=occupants, already_near=math.dist(origin, destination) <= radius)
        result["moves"].append(step)
        if occupants:
            return result
        positions[name] = destination
    result["projected_m"] = positions
    return result
