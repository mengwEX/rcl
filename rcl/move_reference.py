"""Bind follow-up labels to a caller's offers after one verified hand or tool move."""

import json
import math
import re
from dataclasses import dataclass, field, replace
from fractions import Fraction

from . import cues, peers
from .checker import validate
from .compact import COMPACT, _offset, expand
from .language import DIRECTIONS, RCLError, check_source, compile_rcl
from .receipt import verify_success

_OPPOSITE = {a: b for a, v in DIRECTIONS.items() for b, w in DIRECTIONS.items()
             if v == tuple(-x for x in w)}
_GEOMETRY = ("LIMIT", "UNREACHABLE", "COLLISION")


def _site(tree, path):
    node = next((n for n in tree["nodes"] if n["path"] == path), None)
    point = tree.get("scene", {}).get("sites", {}).get(path)
    if not point or not node or node["role"] not in ("hand", "tool"):
        raise RCLError("FEEDBACK_LOST", "Expected a measured hand or tool site")
    return node, point


def _same_point(before, after, target):
    node, a = _site(before, target)
    other, b = _site(after, target)
    if a["site"] != b["site"] or node["role"] != other["role"]:
        raise RCLError("TARGET", "Changed role or measured site")
    return node, a["position_m"], b["position_m"]


@dataclass(frozen=True)
class MotionResolution:
    """The host may submit only a selected source to its ordinary authorization checks."""

    status: str
    intent: str | None = None
    source: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class MotionOffer:
    """The host keeps the menu and supplies a fresh observation before dispatch."""

    movement: "Movement"
    choices: tuple

    def preflight(self, host):
        """Filter geometry refusals on this device without adding a replacement action."""
        tree = host.observe()
        current = self.movement.offer(tree, [source for _, source in self.choices])
        if current != self:
            raise RCLError("STALE", "Changed motion bindings")
        keep, refused = [], {}
        for _, source in current.choices:
            answer = host.check(tree["snapshot"], source, syntax=COMPACT)
            if isinstance(answer, dict) and answer.get("status") == "rejected":
                reason = answer.get("error")
                if isinstance(reason, dict) and reason.get("code") in _GEOMETRY:
                    refused[source] = reason["code"]
                    continue
                raise RCLError("PRECONDITION", "Preflight failed outside a geometry check")
            canonical = expand(source, tree)
            duration = validate(compile_rcl(canonical), tree)
            if (not isinstance(answer, dict) or answer.get("status") != "valid"
                    or answer.get("canonical") != canonical or type(answer.get("planned_ms")) is not int
                    or answer["planned_ms"] != duration):
                raise RCLError("PRECONDITION", "The host did not confirm this exact compact call")
            keep.append(source)
        self.movement._check(host.observe())
        if not keep:
            raise RCLError("NO_CHOICE", "The device refused every offered motion")
        return self.movement.offer(tree, keep), refused

    def describe(self):
        move = self.movement
        info = {"target": move.target, "direction": move.direction, "requested_mm": move.distance_m*1000,
                "duration_ms": move.ms, "measured_body_mm": [v*1000 for v in move.actual_m],
                "start_world_m": list(move.start_m), "available": [key for key, _ in self.choices]}
        for label, source in self.choices:
            if label == "select(wait)":
                info["wait_ms"] = int(source[len("wait_ms("):-1])
        return info

    def context(self, tree, refused):
        """Show measured progress and preflight reasons without quoting executable history."""
        if not isinstance(refused, dict) or any(v not in _GEOMETRY for v in refused.values()):
            raise RCLError("PRECONDITION", "Expected only device geometry refusals")
        # Rebuild the full set to reject changed bindings, ambiguous labels
        # and overlaps. Refused calls are never added back to the live menu.
        full = self.movement.offer(tree, [*(s for _, s in self.choices), *refused])
        if not self.choices or full.choices[:len(self.choices)] != self.choices:
            raise RCLError("STALE", "Changed motion bindings")
        blocked = {key.removeprefix("select(").removesuffix(")"): refused[source]
                   for key, source in full.choices[len(self.choices):]}
        return {**self.describe(), "unavailable": blocked}

    def controls(self, tree, refused):
        """Present a wait with its exact duration and link refused intents to an explicit decline."""
        self.context(tree, refused)
        return MotionControls(self, tuple(refused.items()))

    def intents(self, tree, *, effects=False):
        """Describe what a request could mean before exposing device feasibility."""
        if type(effects) is not bool:
            raise RCLError("INPUT", "Use a boolean to request intent effects")
        if self.movement.offer(tree, [s for _, s in self.choices]) != self:
            raise RCLError("STALE", "Changed motion bindings")
        labels = ["intent(" + key[7:] for key, _ in self.choices]
        info = {**self.describe(), "available": [*labels, "decline()"]}
        if effects:
            # Explain the goal before preflight. None of these descriptions
            # supplies a source or promises a particular measured result.
            meanings = {}
            for label in labels:
                if label == "intent(wait)":
                    effect = dict(goal="hold", ms=info["wait_ms"])
                elif label == "intent(start_position)":
                    effect = dict(goal="return_to_start", frame="world", position="start_world_m",
                                  ms=self.movement.ms)
                else:
                    same = label == "intent(repeat)"
                    axis = self.movement.direction if same else _OPPOSITE[self.movement.direction]
                    effect = dict(goal="same_direction" if same else "reverse_direction", frame="body",
                                  direction=axis, mm=info["requested_mm"], ms=self.movement.ms)
                meanings[label] = effect
            info["effects"] = meanings
        return info

    def resolve_intent(self, answer, tree, allowed, refused):
        """Intersect the named intent with the preflight result. Never choose a substitute."""
        check_source(answer)
        labels = self.intents(tree)["available"]
        if not isinstance(allowed, MotionOffer) or allowed.movement != self.movement:
            raise RCLError("STALE", "Expected a preflight of this movement")
        allowed.context(tree, refused)
        remaining = tuple(pair for pair in self.choices if pair[1] not in refused)
        if allowed.choices != remaining or len(remaining) + len(refused) != len(self.choices):
            raise RCLError("PRECONDITION", "Preflight does not partition the original offer")
        token = answer.strip()
        if token == "decline()":
            return MotionResolution("declined")
        for label, (key, source) in zip(labels[:-1], self.choices, strict=True):
            if token != label:
                continue
            name = key[7:-1]
            if source in refused:
                return MotionResolution("blocked", name, reason=refused[source])
            return MotionResolution("selected", name, allowed.bind(key, tree))
        raise RCLError("NO_CHOICE", "Choose exactly one displayed intent or decline()")

    def bind(self, answer, tree):
        check_source(answer)
        current = self.movement.offer(tree, [source for _, source in self.choices])
        if current != self:
            raise RCLError("STALE", "Changed motion bindings")
        for label, source in self.choices:
            if answer.strip() == label:
                return source
        raise RCLError("NO_CHOICE", "Choose exactly one displayed motion label")


@dataclass(frozen=True)
class MotionControls:
    """A separate response format. Never infer a refusal from a malformed program."""

    offer: MotionOffer
    refusals: tuple = field(repr=False)

    @property
    def choices(self):
        return tuple((source if label == "select(wait)" else label, source)
                     for label, source in self.offer.choices)

    def describe(self, tree):
        info = self.offer.context(tree, dict(self.refusals))
        replies = {key[7:-1]: label for (key, _), (label, _) in zip(self.offer.choices, self.choices, strict=True)}
        replies.update({name: "decline()" for name in info["unavailable"]})
        return {**info, "available": [*(label for label, _ in self.choices), "decline()"],
                "reply_by_intent": replies}

    def bind(self, answer, tree):
        """Return the exact checked line, or None only for a literal decline()."""
        check_source(answer)
        self.describe(tree)
        token = answer.strip()
        if token == "decline()":
            return None
        for label, source in self.choices:
            if label == token:
                return source
        raise RCLError("NO_CHOICE", "Choose one motion control, a listed timed wait or decline()")


@dataclass(frozen=True)
class Movement:
    target: str
    direction: str
    distance_m: float
    ms: int
    actual_m: tuple
    start_m: tuple
    observation: str = field(repr=False)

    def _check(self, tree):
        if peers._encode(tree) != self.observation:
            raise RCLError("STALE", "Expected the last verified movement observation")

    def after_wait(self, before, source, receipt, after, *, request_id):
        self._check(before)
        verified = verify_success(before, source, receipt, after, request_id=request_id, syntax=COMPACT)
        if verified["reports"] or not peers.WAIT.fullmatch(source):
            raise RCLError("PRECONDITION", "Bridge one successful wait at a time")
        _same_point(before, after, self.target)
        return replace(self, observation=peers._encode(after))

    def _label(self, source, tree):
        check_source(source)
        valid_wait = peers.WAIT.fullmatch(source)
        call = peers.CALL.fullmatch(source)
        if not valid_wait and (not call or call[1] != self.target
                               or not source.startswith((self.target+".move_mm(", self.target+".reach_mm("))):
            raise RCLError("NO_CHOICE", "Use one compact call on the measured site or a single wait")
        program = compile_rcl(expand(source, tree))
        if valid_wait:
            return "wait"
        step, = program["steps"]
        action, = step["do"]
        if action["target"] != self.target or action["ms"] != self.ms:
            raise RCLError("NO_CHOICE", "Use the same target and duration")
        if action["op"] == "move" and action["frame"] == "body" and action["distance_m"] == self.distance_m:
            if action["direction"] == self.direction:
                return "repeat"
            if action["direction"] == _OPPOSITE[self.direction]:
                return "opposite"
        if action["op"] == "reach":
            # Reuse compact's six-place millimetre rounding for a fixed world point.
            start = [float(s[:-2])/1000 for s in _offset(self.start_m, (0, 0, 0))]
            if action["frame"] == "world" and math.dist(start, action["position_m"]) < 1e-12:
                return "start_position"
        raise RCLError("NO_CHOICE", "Expected the same or opposite body move, or the measured start in world axes")

    def offer(self, tree, calls):
        """Only label available calls in their original order. Never supply a missing action."""
        self._check(tree)
        if not isinstance(calls, (list, tuple)) or not 1 <= len(calls) <= 4:
            raise RCLError("BUDGET", "Supply one to four distinct authorized calls")
        choices = tuple((f"select({self._label(source, tree)})", source) for source in calls)
        if len({key for key, _ in choices}) != len(choices):
            raise RCLError("AMBIGUOUS", "Two calls have the same motion label")
        return MotionOffer(self, choices)


@dataclass(frozen=True)
class HeightPlan:
    """Resolve one preselected response after verified height measurements. Never dispatch."""

    choice: cues.Plan
    opening: str
    request_id: str
    threshold_mm: int
    delta_error_mm: float = 0

    @classmethod
    def read(cls, source, tree, *, menu, openings, request_id, threshold_mm, delta_error_mm=0):
        """Read an offered opening and a height rule together, before either can run.

        The host supplies both menus, the measurement threshold and the request ID.
        Only LF or CRLF separates lines. Allow one final newline.
        """
        check_source(source)
        if not isinstance(menu, cues.Menu):
            raise RCLError("INPUT", "Supply the current conditional menu")
        if not isinstance(openings, (list, tuple)) or not 1 <= len(openings) <= 64:
            raise RCLError("BUDGET", "Offer 1 to 64 opening lines")
        for line in openings:
            check_source(line)
            if not line.strip() or line.splitlines() != [line]:
                raise RCLError("SYNTAX", "Offer one opening per line")
        if len(set(openings)) != len(openings):
            raise RCLError("AMBIGUOUS", "Do not repeat an opening")
        lines = source.replace("\r\n", "\n").removesuffix("\n").split("\n")
        if len(lines) != 2 or any("\r" in line for line in lines):
            raise RCLError("SYNTAX", "Expected one opening and one conditional line")
        opening, rule = (line.strip(" \t") for line in lines)
        if opening not in openings:
            raise RCLError("SCOPE", "Choose an offered opening")
        return cls(menu.select(rule, tree), opening, request_id, threshold_mm, delta_error_mm)

    def __post_init__(self):
        if not isinstance(self.choice, cues.Plan) or not isinstance(self.choice.menu, cues.Menu):
            raise RCLError("INPUT", "Select one conditional call before the opening")
        if type(self.threshold_mm) is not int or self.threshold_mm < 1:
            raise RCLError("INPUT", "Expected a positive whole number of millimeters")
        bound = self.delta_error_mm
        if type(bound) not in (int, float) or (type(bound) is float and not math.isfinite(bound)) or bound < 0:
            raise RCLError("INPUT", "Expected a finite nonnegative error bound for the height change in mm")
        if not isinstance(self.request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", self.request_id):
            raise RCLError("INPUT", "Supply the original opening request ID")
        menu = self.choice.menu
        if menu.vocabulary != ("fell", "rose"):
            raise RCLError("SCOPE", "Offer both rose and fell for measured height changes")
        before = json.loads(menu.observation)
        menu.select(self.choice.source, before)
        program = compile_rcl(expand(self.opening, before))
        elapsed = validate(program, before)
        steps = program["steps"]
        actions = steps[0].get("do", ()) if len(steps) == 1 else ()
        if tuple(sorted(a["target"] for a in actions)) != menu.paths:
            raise RCLError("SCOPE", "The opening must measure all eligible parts together exactly once")
        for action in actions:
            node, _ = _site(before, action["target"])
            if (action["op"] != "move" or action["frame"] != "body" or action["ms"] != elapsed
                    or action["distance_m"] <= node["actions"]["move"]["tolerance_m"]):
                raise RCLError("PRECONDITION", "Expected simultaneous full-length body moves above tolerance")

    def resolve(self, receipt, current, *, required_tag=None):
        """Accept only the opening's immediate ending and the original instruction."""
        menu = self.choice.menu
        before = json.loads(menu.observation)
        movements = from_moves(before, self.opening, receipt, current, request_id=self.request_id)
        if before.get("instruction_revision") != current.get("instruction_revision"):
            raise RCLError("STALE", "The instruction changed during the opening")
        if required_tag != menu.required_tag:
            raise RCLError("STALE", "The requested condition changed")
        readings = {}
        error = self.delta_error_mm
        if type(error) is float:
            error = Fraction(str(error))
        for move in movements:
            _, start, end = _same_point(before, current, move.target)
            # Keep even a small error bound at an inclusive boundary.
            z = (Fraction(str(end[2]))-Fraction(str(start[2])))*1000
            if z-error >= self.threshold_mm:
                readings[move.target] = ["rose"]
            elif z+error <= -self.threshold_mm:
                readings[move.target] = ["fell"]
            elif abs(z)+error < self.threshold_mm:
                readings[move.target] = []
            else:
                readings[move.target] = None
        # Keep Plan.resolve strict on ordinary stale menus. Recheck all choices
        # against the new tree before binding the original line to this receipt.
        fresh = cues.offer(current, menu.paths, menu.vocabulary, menu.methods,
                           required_tag=required_tag, selector=menu.selector)
        selection = fresh.select(self.choice.source, current)
        sample = {"exposure": "move."+self.request_id, "readings": readings, "required_tag": required_tag}
        view = cues.observe(current, fresh.paths, fresh.vocabulary, **sample)
        return selection.resolve(view, current, **sample)


def from_move(before, source, receipt, after, *, request_id):
    """Bind to one complete body-axis move with independent world endpoint feedback."""
    moves = from_moves(before, source, receipt, after, request_id=request_id)
    if len(moves) != 1:
        raise RCLError("PRECONDITION", "Expected one measured move")
    return moves[0]


def from_moves(before, source, receipt, after, *, request_id):
    """Check the endpoints of one group of equal-duration, body-axis translations.

    Each part must move for the entire measured interval. Return all checked
    references in command order or fail the group without returning a subset.
    """
    verified = verify_success(before, source, receipt, after, request_id=request_id, syntax=COMPACT)
    if not verified["reports"]:
        raise RCLError("PRECONDITION", "Expected measured moves")
    return tuple(_movement(before, after, report, verified["elapsed_ms"]) for report in receipt["reports"])


def _movement(before, after, report, elapsed_ms):
    action = report["action"]
    if action["op"] != "move" or action["frame"] != "body" or action["ms"] != elapsed_ms:
        raise RCLError("PRECONDITION", "Expected a body-axis move with no other steps")
    target = action["target"]
    node, start, end = _same_point(before, after, target)
    if action["distance_m"] <= node["actions"]["move"]["tolerance_m"]:
        raise RCLError("PRECONDITION", "A stationary site must not be able to pass")
    yaw = before["scene"]["body_yaw_rad"]
    c, s = math.cos(yaw), math.sin(yaw)
    x, y, z = report["actual"]
    delta = [b-a for a, b in zip(start, end, strict=True)]
    if math.dist((c*x-s*y, s*x+c*y, z), delta) > 1e-8:
        raise RCLError("FEEDBACK_LOST", "World endpoints disagree with the measured body displacement")
    return Movement(target, action["direction"], action["distance_m"], action["ms"],
                    tuple(report["actual"]), tuple(start), peers._encode(after))
