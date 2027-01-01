"""Remember one calibrated finger displacement across explicitly verified waits."""

import math
import re
from dataclasses import dataclass, field, replace

from . import peers
from .checker import validate
from .compact import COMPACT, expand
from .hand import direction_names
from .language import DIRECTIONS, RCLError, check_source, compile_rcl
from .pose import dot, unit
from .receipt import verify_success

_LABEL = re.compile(r"(@same|@other)\.move_mm\(([a-z_]+),[0-9.]+(,[0-9]+ms)?\)")


def _finger(tree, target):
    nodes = {n["path"]: n for n in tree["nodes"]}
    finger = nodes.get(target)
    hand = nodes.get(target.rpartition(".")[0])
    if not finger or finger["role"] != "finger" or not hand or hand["role"] != "hand":
        raise RCLError("TARGET", "Expected a finger immediately below a hand")
    names = direction_names(finger, "move", finger["actions"].get("move", {}))
    if not names:
        raise RCLError("DIRECTION", "Use the device's calibrated finger names")
    return hand, names


def _site(tree, target):
    value = tree.get("scene", {}).get("sites", {}).get(target)
    if not value or not value.get("site"):
        raise RCLError("FEEDBACK_LOST", "A named physical finger site is required")
    return value


def _world_delta(tree, hand, movement):
    """Apply the initial hand orientation in body axes, then the initial body heading."""
    try:
        x, y, z, w = unit(hand["state"]["orientation_xyzw"])
        yaw = tree["scene"]["body_yaw_rad"]
    except (ValueError, KeyError, TypeError) as exc:
        raise RCLError("FRAME", "Missing hand orientation or heading") from exc
    a, b, c = movement
    u = [x, y, z]
    cross = [y*c-z*b, z*a-x*c, x*b-y*a]
    rotated = [(2*w*w-1)*d + 2*dot(u, movement)*i + 2*w*j for d, i, j in zip(movement, u, cross)]
    a, b, c = rotated
    return [math.cos(yaw)*a-math.sin(yaw)*b, math.sin(yaw)*a+math.cos(yaw)*b, c]


@dataclass(frozen=True)
class PadOffer:
    """A display name resolves to exactly one original compact source."""

    peers: peers.Offer
    travel: "PadTravel"
    choices: tuple
    relative: bool

    def describe(self):
        info = self.peers.describe()
        info.update(requested_mm=self.travel.requested_mm, measured_mm=self.travel.measured_mm,
                    available=[label for label, _ in self.choices])
        info["same_way" if self.relative else "earlier_direction"] = self.travel.direction
        return info

    def bind(self, answer, tree):
        check_source(answer)
        self.travel.check(tree)
        current = self.travel.offer(tree, self.peers.other, [s for _, s in self.peers.choices],
                                    relative=self.relative)
        if current != self:
            raise RCLError("STALE", "Changed finger bindings")
        for label, key in self.choices:
            if answer.strip() == label:
                return self.peers.bind(key, tree)
        raise RCLError("NO_CHOICE", "Select one named finger choice or the displayed wait")


@dataclass(frozen=True)
class PadTravel:
    target: str
    direction: str
    requested_mm: float
    measured_mm: float
    observation: str = field(repr=False)

    def check(self, tree):
        if peers._encode(tree) != self.observation:
            raise RCLError("STALE", "Expected the latest verified finger observation")

    def after_wait(self, before, source, receipt, after, *, request_id):
        self.check(before)
        checked = verify_success(before, source, receipt, after, request_id=request_id, syntax=COMPACT)
        if checked["reports"] or not peers.WAIT.fullmatch(source):
            raise RCLError("PRECONDITION", "Bridge one successful wait at a time")
        if _site(before, self.target)["site"] != _site(after, self.target)["site"]:
            raise RCLError("TARGET", "Changed finger site during wait")
        return replace(self, observation=peers._encode(after))

    def offer(self, tree, other, calls, *, relative=True, same_direction=False):
        """Name existing choices, optionally limiting moves to the previous anatomical direction."""
        self.check(tree)
        if type(relative) is not bool or type(same_direction) is not bool:
            raise RCLError("INPUT", "Use boolean naming and direction options")
        menu = peers.offer(tree, self.target, other, calls)
        allowed = []
        labels = {}
        for key, source in menu.choices:
            program = compile_rcl(expand(source, tree))
            validate(program, tree)
            if peers.WAIT.fullmatch(key):
                allowed.append(source)
                labels[key] = key
                continue
            match = _LABEL.fullmatch(key)
            if not match:
                raise RCLError("NO_CHOICE", "Expected a finger move or wait")
            prefix, name, duration = match.groups()
            action, = program["steps"][0]["do"]
            _, names = _finger(tree, action["target"])
            if names.get(name) != action["direction"]:
                raise RCLError("DIRECTION", "Use a calibrated finger direction in each offer")
            if same_direction and name != self.direction:
                continue
            way = "same_way" if relative and name == self.direction else name
            roles = [role for role, mm in (("requested", self.requested_mm), ("measured", self.measured_mm))
                     if math.isclose(action["distance_m"]*1000, mm, rel_tol=0, abs_tol=1e-9)]
            if not roles:
                raise RCLError("NO_CHOICE", "Offer only the requested or measured distance")
            allowed.append(source)
            for role in roles:
                label = f"{prefix}.move_by({way},{role}{duration or ''})"
                if label in labels:
                    raise RCLError("AMBIGUOUS", "Two choices have the same finger label")
                labels[label] = key
        if not allowed:
            raise RCLError("NO_CHOICE", "No authorized option remains")
        if len(allowed) != len(menu.choices):
            menu = peers.offer(tree, self.target, other, allowed)
        return PadOffer(menu, self, tuple(labels.items()), relative)


def from_move(before, source, receipt, after, *, request_id):
    """Require a finger move with matching local feedback and independent world endpoints."""
    checked = verify_success(before, source, receipt, after, request_id=request_id, syntax=COMPACT)
    if checked["reports"] != 1:
        raise RCLError("PRECONDITION", "Expected a single finger move")
    report, = receipt["reports"]
    action = report["action"]
    target = action["target"]
    if action["op"] != "move" or action["ms"] != checked["elapsed_ms"]:
        raise RCLError("PRECONDITION", "Expected a finger move without other steps")
    hand, names = _finger(before, target)
    name = next((k for k, v in names.items() if v == action["direction"]), None)
    if not name:
        raise RCLError("DIRECTION", "No calibrated name for the movement")
    a, b = _site(before, target), _site(after, target)
    delta = [y-x for x, y in zip(a["position_m"], b["position_m"])]
    if a["site"] != b["site"] or math.dist(_world_delta(before, hand, report["actual"]), delta) > 1e-8:
        raise RCLError("FEEDBACK_LOST", "Finger readings disagree with the measured move")
    measured = round(1000*dot(DIRECTIONS[action["direction"]], report["actual"]), 3)
    if measured <= 0:
        raise RCLError("PRECONDITION", "Measured travel does not advance along the commanded axis")
    return PadTravel(target, name, action["distance_m"]*1000, measured, peers._encode(after))
