"""Optional handling client. Keep the intended final placements separate from a proposed script."""

import math
import re
from dataclasses import dataclass

from . import projection, references, script, transfer
from .conformance import check_tree
from .language import RCLError, check_source

CALL = re.compile(r"([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*)\.expect\(([^\r\n]*)\)")
FIRST = re.compile(r"([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*)\.expect_first\(([ \t]*@?[a-z][a-z0-9_]*[ \t]*)\)")


@dataclass(frozen=True)
class _Goal:
    tool: str
    pairs: tuple
    device: str
    fixed: tuple
    radius: float

    def verify(self, tree, projected=None):
        device, _, _ = transfer._device(tree, self.tool, self.pairs)
        if device != self.device:
            raise RCLError("STALE", "Handling profile or reference identity changed")
        points = tree["scene"]["objects"]
        for target, initial in self.fixed:
            if math.dist(points[target]["position_m"], initial) > self.radius:
                raise RCLError("STALE", "Expected destination shifted", target=target)
        positions = projected if projected is not None else {
            k: v["position_m"] for k, v in points.items() if v["role"] == "object"}
        distances = []
        for i, (item, target) in enumerate(self.pairs):
            point = points[target]
            anchor = point.get("anchor")
            if projected is not None and anchor:
                xyz = [a+b for a, b in zip(positions[anchor["object"]], anchor["offset_m"])]
            else:
                xyz = point["position_m"]
            distance = math.dist(positions[item], xyz)
            occupants = sorted(k for k, pos in positions.items() if k != item and math.dist(pos, xyz) <= self.radius)
            if distance > self.radius or occupants:
                raise RCLError("PROJECTED_GOAL" if projected is not None else "GOAL",
                               "Expected the named object alone at this destination",
                               pair=i, object=item, target=target, occupied_by=occupants,
                               distance_m=distance, capture_m=self.radius)
            distances.append(distance)
        return dict(snapshot=tree["snapshot"], pairs=[list(pair) for pair in self.pairs],
                    distance_m=distances, capture_m=self.radius)


def _prepare(expectation, source, tree, slots, tags):
    check_source(expectation)
    check_tree(tree)
    statement, *tail = expectation.strip().split("\n")
    match = CALL.fullmatch(statement.strip())
    pickup = FIRST.fullmatch(tail[0].strip()) if tail else None
    if not match or len(tail) > 1 or (tail and not pickup):
        raise RCLError("SYNTAX", "Expected tool.expect and an optional tool.expect_first on the next line")
    if "scene" not in tree:
        raise RCLError("UNSUPPORTED", "Placements need a measured scene")
    points = tree["scene"]["objects"]
    tool, raw = match.groups()
    if pickup and pickup[1] != tool:
        raise RCLError("CONFLICT", "Specify the first pickup on the same tool")
    first = references.resolve(pickup[2].strip(), "object", points, tags) if pickup else None
    args = [arg.strip() for arg in raw.split(",")]
    if len(args) % 2 or not 2 <= len(args) <= 2*transfer.MAX_PAIRS:
        raise RCLError("ARITY", "Supply one to three final object,target pairs")
    pairs = tuple((references.resolve(a, "object", points, tags), references.resolve(b, "target", points, tags))
                  for a, b in zip(args[::2], args[1::2]))
    if any(len(set(row)) != len(row) for row in zip(*pairs)):
        raise RCLError("CONFLICT", "A final placement cannot repeat a load or destination")
    device, node, _ = transfer._device(tree, tool, pairs)
    fixed = tuple((k, tuple(points[k]["position_m"])) for _, k in pairs if "anchor" not in points[k])
    goal = _Goal(tool, pairs, device, fixed, node["handling"]["capture_m"])
    effect = projection.project(source, tree, slots=slots, tags=tags)
    projection.require_clear(effect)
    if effect["moves"] and not effect["preview"]["legs"][0].startswith(tool+".pick("):
        raise RCLError("CONFLICT", "The expectation and script require the same tool")
    effect["expected"] = goal.verify(tree, effect["projected_m"])
    if first is not None:
        actual = effect["moves"][0]["object"] if effect["moves"] else None
        if actual != first:
            raise RCLError("FIRST_PICK", "The proposed first pickup does not match the declaration",
                           expected=first, actual=actual)
        effect["first_pick"] = first
    return goal, effect


def preview(expectation, source, tree, *, slots=script.MAX_SLOTS, tags=False):
    """Reject a projected miss. A successful preview is not a receipt or a proof of stability."""
    return _prepare(expectation, source, tree, slots, tags)[1]


def dispatch(expectation, source, tree, slots, request, *, tags=False):
    """Check before the first dispatch, then verify the same pairs after the last measured leg."""
    try:
        goal, effect = _prepare(expectation, source, tree, slots, tags)
    except RCLError as exc:
        return dict(status="rejected", error=exc.detail, preview=None, legs=[])
    result = yield from script.dispatch(effect["bound"], tree, slots, request)
    if result["status"] == "succeeded":
        try:
            result["measured"] = goal.verify(result["legs"][-1]["after"])
        except RCLError as exc:
            result.update(status="failed", error=exc.detail)
    return result
