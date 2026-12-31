"""Read-only point projection for a complete handling script. Never dispatches a movement."""

import math

from . import handling, references, script, transfer
from .language import RCLError, check_source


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
    column = node["handling"].get("pickup_column")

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
        if column:
            step["blocked_by"] = handling.obstructions(positions, name, column)
        result["moves"].append(step)
        if occupants or step.get("blocked_by"):
            return result
        positions[name] = destination
    result["projected_m"] = positions
    return result


def require_clear(effect):
    """Report the first obstruction in a projection before the client sends anything."""
    for i, move in enumerate(effect["moves"]):
        if move.get("blocked_by"):
            raise RCLError("PROJECTED_BLOCKED", "Earlier placement may obstruct a later pickup",
                           pair=i, target=move["object"], blocked_by=move["blocked_by"])
        if move["occupied_by"]:
            raise RCLError("PROJECTED_OCCUPIED", "A later destination may be occupied",
                           pair=i, target=move["target"], occupied_by=move["occupied_by"])


def _placement(load, key, target, initial):
    step = dict(load=load, to=key)
    if "anchor" in target:
        anchor = target["anchor"]
        x, y, z = anchor["offset_m"]
        if x == y == 0 and z > 0:
            return dict(step, above=anchor["object"], dz_m=z)
        return dict(step, anchor=anchor["object"], offset_m=[x, y, z])
    # Preserve every exact coincidence, even if the original position is now vacant.
    matches = sorted(k for k, obj in initial.items()
                     if obj["role"] == "object" and obj["position_m"] == target["position_m"])
    return dict(step, at_start_of=matches)


def final_releases(source, tree, *, slots=script.MAX_SLOTS, tags=False):
    """Last release per moved load in program order, with no task-specific labels.

    Project the entire script before reporting any releases. An anchor can move
    after the last release at it. Report this displacement separately.
    """
    effect = project(source, tree, slots=slots, tags=tags)
    require_clear(effect)
    moves, final = effect["moves"], effect["projected_m"]
    points = tree["scene"]["objects"]
    last = {m["object"]: i for i, m in enumerate(moves)}
    releases = []
    for load, i in sorted(last.items(), key=lambda entry: entry[1]):
        move = moves[i]
        key = move["target"]
        target = points[key]
        step = _placement(load, key, target, points)
        step["pair"] = i
        step["shared_tags"] = sorted(set(points[load].get("tags", ())).intersection(target.get("tags", ())))
        if "anchor" in target:
            anchor = target["anchor"]
            end = [x+d for x, d in zip(final[anchor["object"]], anchor["offset_m"])]
            step["anchor_shift_m"] = math.dist(move["to_m"], end)
        releases.append(step)
    return dict(snapshot=effect["snapshot"], bound=effect["bound"], transfers=len(moves),
                first_pick=moves[0]["object"] if moves else None, releases=releases,
                no_transfer_for=sorted(final.keys()-last.keys()))


def dispatch(source, tree, slots, request):
    """Optional conservative preflight of literal scripts. Always repeat measured checks on dispatch."""
    try:
        check_source(source)
        if "\n" in source.strip() or ".transfer" in source:
            require_clear(project(source, tree, slots=slots))
    except RCLError as exc:
        return dict(status="rejected", error=exc.detail, preview=None, legs=[])
    return (yield from script.dispatch(source, tree, slots, request))
