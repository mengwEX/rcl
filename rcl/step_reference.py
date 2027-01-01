"""Client-side direction names based on one verified, completed foot placement."""

import math
import re
from dataclasses import dataclass, field

from . import peers
from .checker import validate
from .compact import COMPACT, expand
from .landing import FEET
from .language import RCLError, check_source, compile_rcl
from .receipt import verify_revision, verify_success

_OPPOSITE = {"forward": "back", "back": "forward", "left": "right", "right": "left"}
_STEP = re.compile(r"(@(?:same|other)\.step_mm\()([a-z]+)(,[^()]+\))")


@dataclass(frozen=True)
class StepOffer:
    """One displayed list and its exact compact sources. A choice never causes dispatch."""

    peers: peers.Offer
    landing: "Landing"
    choices: tuple

    @property
    def way(self):
        return self.landing.direction

    def describe(self):
        return {"@same": self.peers.same, "@other": self.peers.other,
                "same_way": self.way, "opposite_way": _OPPOSITE[self.way],
                "available": [label for label, _ in self.choices]}

    def bind(self, answer, tree):
        check_source(answer)
        current = self.landing.offer(tree, [s for _, s in self.peers.choices])
        if current != self:
            raise RCLError("STALE", "Changed step bindings")
        for label, key in self.choices:
            if answer.strip() == label:
                return self.peers.bind(key, tree)
        raise RCLError("NO_CHOICE", "Copy a single displayed step or wait")


@dataclass(frozen=True)
class Landing:
    foot: str
    direction: str
    distance_m: float
    observation: str = field(repr=False)

    def offer(self, tree, calls, *, same_distance=False):
        """Re-label a subset of current, authorized calls, never adding a step or a wait."""
        if self.observation != peers._encode(tree):
            raise RCLError("STALE", "A landing needs its original final observation")
        if type(same_distance) is not bool:
            raise RCLError("INPUT", "Specify whether the caller fixed the distance")
        other, = (foot for foot in FEET if foot != self.foot)
        menu = peers.offer(tree, self.foot, other, calls)
        ways = {self.direction: "same_way", _OPPOSITE[self.direction]: "opposite_way"}
        labels = []
        for key, source in menu.choices:
            program = compile_rcl(expand(source, tree))
            validate(program, tree)
            if peers.WAIT.fullmatch(key):
                labels.append((key, key))
                continue
            match = _STEP.fullmatch(key)
            if not match or match[2] not in ways:
                raise RCLError("NO_CHOICE", "Use a step along the previous axis or a wait")
            action, = program["steps"][0]["do"]
            node = next(n for n in tree["nodes"] if n["path"] == action["target"])
            if "landing" not in node["actions"]["step"]:
                raise RCLError("PRECONDITION", "The offered foot lacks measured landing support")
            if same_distance and not math.isclose(action["distance_m"], self.distance_m, rel_tol=0, abs_tol=1e-12):
                continue
            labels.append((match[1]+ways[match[2]]+match[3], key))
        if not labels:
            raise RCLError("NO_CHOICE", "No offered step has the requested length")
        if len(labels) != len(menu.choices):
            originals = dict(menu.choices)
            menu = peers.offer(tree, self.foot, other, [originals[key] for _, key in labels])
        return StepOffer(menu, self, tuple(labels))


def from_landing(before, source, receipt, tree, *, request_id):
    """Accept one measured step, even if a new instruction cancelled its unstarted tail."""
    if isinstance(receipt, dict) and receipt.get("status") == "interrupted":
        checked = verify_revision(before, source, receipt, tree, request_id=request_id, syntax=COMPACT)
        if checked["interrupted_ms"]:
            raise RCLError("PRECONDITION", "An interrupted swing cannot establish a landing")
    else:
        checked = verify_success(before, source, receipt, tree, request_id=request_id, syntax=COMPACT)
    if checked["reports"] != 1:
        raise RCLError("PRECONDITION", "Use a receipt with exactly one completed step")
    report, = receipt["reports"]
    action = report["action"]
    if (action["op"] != "step" or "landing" not in report or action["target"] not in FEET
            or action["direction"] not in _OPPOSITE or checked["elapsed_ms"] != action["ms"]):
        raise RCLError("PRECONDITION", "The reference must be a measured step with no intervening actions")
    return Landing(action["target"], action["direction"], action["distance_m"], peers._encode(tree))
