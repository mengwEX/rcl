"""Opt-in, snapshot-bound RCL source for agents. Expand into the existing profiles."""

import math
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal

from . import handling
from .checker import validate
from .hand import direction_names
from .language import (
    DIRECTIONS,
    MAX_ITEMS,
    MAX_MS,
    MAX_WIDTH,
    NAME,
    RCLError,
    _Parser,
    budget,
    check_source,
    compile_rcl,
)
from .sweep import approach, stroke

COMPACT = "compact/0.4"
NUMBER = re.compile(r"-?[0-9]{1,6}(?:\.[0-9]{1,6})?")
TIME = re.compile(r"([0-9]{1,6})ms")
QUOTED_NAME = re.compile(r'"([a-z][a-z0-9_]*)"')
# A name carries its units. Every argument is a literal, never an expression.
SIGNATURES = {
    "reach": ("reach", "id"),
    "reach_mm": ("reach", "x,y,z"),
    "offset_mm": ("reach", "id,dx,dy,dz"),
    "move_from_mm": ("reach", "id,direction,distance"),
    "move_mm": ("move", "direction,distance"),
    "step_mm": ("step", "direction,distance"),
    "rotate_deg": ("rotate", "axis,angle"),
    "curl_pct": ("curl", "percent"),
    "stand": ("stand", ""),
    "pose_mm": ("pose", "x,y,z,qx,qy,qz,qw"),
    "sweep": ("path", "object,target"),
    "approach": ("path", "id"),
    "clamp": ("clamp", ""),
    "press_ms": ("press", "id,hold"),
    "go": ("go", "id"),
    "go_mm": ("go", "x,y"),
}


def _supports(verb, cap):
    if verb == "move_from_mm":
        return cap is not None and cap.get(verb) is True
    return bool(cap) and (verb not in ("sweep", "approach") or verb in cap)


def _duration(verb, cap, tick):
    return sum(cap[verb]["segments_ms"]) if verb in ("sweep", "approach") else default_duration(cap, tick)


def default_duration(cap, tick):
    """Use an advertised default, else prefer 800 ms within the grid and range."""
    if "default_ms" in cap:
        ms = cap["default_ms"]
        if type(ms) is not int or ms % tick or not cap["min_ms"] <= ms <= cap["max_ms"]:
            raise RCLError("TIME_GRID", "Invalid device default")
        return ms
    last = cap["max_ms"] // tick * tick
    preferred = max(800, cap["min_ms"])
    result = min(last, (preferred+tick-1)//tick*tick)
    if result < cap["min_ms"]:
        raise RCLError("TIME_GRID", "No usable duration for this action")
    return result


def next_wait(tree, *, max_ms=MAX_MS):
    """Offer one standalone wait for a measured finite clock. This never dispatches or chains waits."""
    if type(max_ms) is not int or not 1 <= max_ms <= MAX_MS:
        raise RCLError("BUDGET", "Choose a positive wait limit within one batch")
    scene = tree.get("scene", {})
    remaining, tick = scene.get("remaining_ms"), scene.get("tick_ms")
    if type(remaining) is not int or remaining < 0:
        raise RCLError("BUDGET", "A finite scene deadline is required")
    if type(tick) is not int or not 1 <= tick <= MAX_MS or remaining % tick:
        raise RCLError("TIME_GRID", "Expected an aligned scene clock")
    if remaining == 0:
        raise RCLError("EPISODE_ENDED", "Reset before starting another episode")
    duration = min(remaining, max_ms // tick * tick)
    if not duration:
        raise RCLError("TIME_GRID", "The wait limit is shorter than one device tick")
    if duration == remaining and tree.get("wait_remaining") is True:
        return "wait_remaining()"
    return f"wait_ms({duration})"


def catalog(tree):
    """Get signatures, units and resolved default times for this exact observation."""
    tick = tree.get("scene", {}).get("tick_ms", 1)
    calls = {}
    for node in tree["nodes"]:
        for verb, (op, fields) in SIGNATURES.items():
            cap = node["actions"].get(op)
            if not _supports(verb, cap) or not cap["enabled"]:
                continue
            path = node["path"]+"."+verb
            calls[path] = dict(op=op, args=fields.split(",") if fields else [], signature=f"{path}({fields})",
                               ms=_duration(verb, cap, tick), locks=cap["locks"][:])
            if "frame" in cap:
                calls[path]["frame"] = cap["frame"]
            if verb == "move_from_mm":
                calls[path]["direction_frame"] = "body"
            if verb == "move_mm" and "direction_names" in cap:
                calls[path]["direction_names"] = direction_names(node, op, cap)
            if verb == "move_mm" and "revision_tick_ms" in cap:
                calls[path]["revision_tick_ms"] = cap["revision_tick_ms"]
            if verb == "step_mm" and "landing" in cap:
                landing = cap["landing"]
                calls[path]["landing"] = dict(min_swing_ms=landing["min_swing_ms"],
                                              settle_ms=landing["settle_ms"],
                                              min_lift_mm=1000*landing["min_lift_m"],
                                              max_drift_mm=1000*landing["max_drift_m"])
            if op in ("move", "step") and "min_m" in cap:
                calls[path].update(directions=cap["directions"][:], min_mm=cap["min_m"]*1000,
                                   max_mm=cap["max_m"]*1000, tolerance_mm=cap["tolerance_m"]*1000)
            if verb == "sweep":
                calls[path].update(batch="alone", timing="fixed")
            if verb == "approach":
                calls[path].update(timing="fixed")
            if verb == "press_ms":
                calls[path].update(timing="by_hold", holds_ms=cap["holds_ms"][:],
                                   overhead_ms=cap["overhead_ms"], refs=cap["refs"][:])
                if "contact_window_ms" in cap:
                    calls[path]["contact_window_ms"] = cap["contact_window_ms"][:]
                if "max_presses" in cap:
                    calls[path]["max_presses"] = cap["max_presses"]
                if "pair_skew_ms" in cap:
                    calls[path]["pair_skew_ms"] = cap["pair_skew_ms"]
        if "handling" in node:
            calls.update(handling.calls(tree, node))
    result = dict(syntax=COMPACT, snapshot=tree["snapshot"], profile=tree["profile"],
                  tick_ms=tick, calls=calls)
    if tree.get("quoted_names") is True:
        result["quoted_names"] = True
    if tree.get("wait_remaining") is True:
        result["wait_remaining"] = True
    return result


def _displacement(yaw, direction, distance):
    """A body-relative displacement at this snapshot, independent of the tool pose."""
    if direction not in DIRECTIONS:
        raise RCLError("DIRECTION", "Use forward, back, left, right, up or down")
    length = Decimal(distance)
    if length <= 0:
        raise RCLError("RANGE", "Distance must be positive")
    if type(yaw) not in (int, float) or not math.isfinite(yaw):
        raise RCLError("FRAME", "A finite body yaw is required")
    c, s = math.cos(yaw), math.sin(yaw)
    x, y, z = DIRECTIONS[direction]
    return [Decimal(str(k))*length for k in (c*x-s*y, s*x+c*y, z)]


def _offset(point, delta):
    coords = []
    for base, change in zip(point, delta):
        value = Decimal(str(base))*1000 + Decimal(change)
        if not value.is_finite() or abs(value) >= 1_000_000:
            raise RCLError("RANGE", "Resolved millimetre coordinate outside source range")
        value = value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN)
        coords.append((format(value, "f").rstrip("0").rstrip(".") if value else "0")+"mm")
    return coords


class _Compact(_Parser):
    def __init__(self, source, tree):
        super().__init__(source)
        self.tree = tree
        self.nodes = {node["path"]: node for node in tree["nodes"]}
        self.scene = tree.get("scene", {})
        self.count = 0
        self.solo = False

    def identifier(self, token):
        if self.tree.get("quoted_names") is True:
            match = QUOTED_NAME.fullmatch(token)
            if match:
                return match[1]
        return token

    def advance(self):
        # The shared lexer skips whitespace and comments. A newline can separate
        # two *complete* outer groups. It never repairs an incomplete argument list.
        self.previous_end = self.offset
        super().advance()

    def arguments(self):
        args = []
        self.take("(")
        if self.token != ")":
            while True:
                if not self.token or self.token in (",", "(", ")", "."):
                    self.fail("Expected an argument")
                args.append(self.take())
                if self.token != ",":
                    break
                self.take(",")
        self.take(")")
        return args

    def command(self, *, parallel=False):
        parts = [self.name()]
        while self.token == ".":
            self.take(".")
            parts.append(self.name())
        if len(parts) < 2:
            self.fail("Use a dotted path from the action catalog")
        verb = parts.pop()
        target = ".".join(parts)
        node = self.nodes.get(target)
        if node is None:
            raise RCLError("NO_TARGET", f"No node {target}", target=target)
        if verb in handling.VERBS and "handling" in node:
            self.solo = verb
            args = self.arguments()
            duration = args.pop() if args and TIME.fullmatch(args[-1]) else None
            return handling.lower(self.tree, node, verb, [self.identifier(s) for s in args], duration)
        if verb not in SIGNATURES:
            choices = [v for v, (name, _) in SIGNATURES.items() if _supports(v, node["actions"].get(name))]
            raise RCLError("OP", f"Use one of {', '.join(choices)} on {target}", target=target)
        op, fields = SIGNATURES[verb]
        cap = node["actions"].get(op)
        if not _supports(verb, cap):
            missing = verb if verb in ("sweep", "approach", "move_from_mm") else op
            raise RCLError("UNSUPPORTED", f"{target} lacks {missing}", target=target, op=op)
        if not cap["enabled"]:
            raise RCLError("DISABLED", cap["reason"], target=target, op=op)
        args = self.arguments()
        tick = self.scene.get("tick_ms", 1)
        if op == "press":
            if not 2 <= len(args) <= 1+cap.get("max_presses", 1):
                self.fail("press_ms requires a switch ID and hold time", "ARITY")
            if parallel and ("pair_skew_ms" not in cap or len(args) != 2):
                self.fail("Only one hold per paired instrument can run in parallel", "CONFLICT")
            ref = self.identifier(args[0])
            if not NAME.fullmatch(ref) or not all(re.fullmatch(r"[0-9]{1,6}", v) for v in args[1:]):
                self.fail("Use a literal switch ID and an integer hold in milliseconds", "UNIT")
            holds = [int(v) for v in args[1:]]
            if any(hold not in cap["holds_ms"] for hold in holds):
                self.fail("Use an advertised press hold", "LIMIT")
            self.count += len(holds)-1
            return ".".join(f"{target}.press({ref},{hold}ms,{cap['overhead_ms']+hold}ms)" for hold in holds)
        ms = args.pop() if args and TIME.fullmatch(args[-1]) else f"{_duration(verb, cap, tick)}ms"
        keys = fields.split(",") if fields else []
        if len(args) != len(keys):
            raise RCLError("ARITY", f"Expected {target}.{verb}({fields}) with optional duration in ms")
        for i, (value, key) in enumerate(zip(args, keys)):
            if key in ("id", "direction", "axis", "object", "target"):
                args[i] = value = self.identifier(value)
                if not NAME.fullmatch(value):
                    raise RCLError("SYNTAX", f"Use an unquoted {key} in {verb}")
            elif not NUMBER.fullmatch(value):
                raise RCLError("UNIT", f"{verb} takes bare decimal {key}. Units are in the verb.")
        if verb == "sweep":
            self.solo = True
            return stroke(self.scene, target, cap, *args, ms)
        if verb == "approach":
            return approach(self.scene, target, cap, args[0], ms)
        if op == "reach":
            if verb in ("offset_mm", "move_from_mm"):
                obj = self.scene.get("objects", {}).get(args[0])
                if obj is None:
                    raise RCLError("NO_REFERENCE", f"Unknown scene object {args[0]}")
                delta = args[1:]
                if verb == "move_from_mm":
                    delta = _displacement(self.scene.get("body_yaw_rad"), *delta)
                args = _offset(obj["position_m"], delta)+["world"]
            elif verb == "reach_mm":
                args = [v+"mm" for v in args]+["world"]
            if "track" not in cap["modes"]:
                args.append("linear")
        elif verb == "go_mm":
            args = [v+"mm" for v in args]+["world"]
        elif op in ("move", "step", "rotate"):
            if verb == "move_mm" and "direction_names" in cap:
                args[0] = direction_names(node, op, cap).get(args[0], args[0])
            args = [args[0], args[1]+("deg" if op == "rotate" else "mm"), cap["frame"]]
        elif op == "curl":
            args = [args[0]+"%"]
        elif op == "pose":
            args = [x+"mm" for x in args[:3]] + ["xyzw("+",".join(args[3:])+")", "world"]
        return f"{target}.{op}(" + ",".join([*args, ms]) + ")"

    def group(self):
        if self.token == "wait_ms":
            self.take()
            args = self.arguments()
            if len(args) != 1 or not re.fullmatch(r"[0-9]{1,6}", args[0]):
                self.fail("wait_ms expects one integer", "UNIT")
            self.count += 1
            return f"wait({args[0]}ms)"
        if self.token != "parallel":
            self.count += 1
            return self.command()
        self.take("parallel")
        self.take("(")
        members = [self.command(parallel=True)]
        self.parallel_separator()
        members.append(self.command(parallel=True))
        while self.token == ",":
            if len(members) == MAX_WIDTH:
                self.fail("Too many parallel actions", "BUDGET")
            self.take(",")
            members.append(self.command(parallel=True))
        self.take(")")
        self.count += len(members)
        return "parallel("+",".join(members)+")"

    def program(self, parts=None):
        output = [f'rcl("{self.tree["profile"]}")']
        while True:
            start = self.start
            if self.token == "wait_remaining" and self.tree.get("wait_remaining") is True:
                self.take()
                if self.arguments() or self.token:
                    self.fail("Use wait_remaining() only as the final group", "BATCH")
                remaining = self.scene.get("remaining_ms")
                if type(remaining) is not int or remaining > MAX_MS:
                    self.fail("The remaining clock must fit a single batch", "BUDGET")
                if remaining == 0:
                    self.fail("Reset before starting another episode", "EPISODE_ENDED")
                elapsed = budget(compile_rcl("".join(output))["steps"]) if self.count else 0
                if elapsed >= remaining:
                    self.fail("No remaining time for a positive wait", "BUDGET")
                output.append(f".wait({remaining-elapsed}ms)")
                self.count += 1
            else:
                output.append("."+self.group())
            if self.solo and (self.count != 1 or self.token):
                if self.solo in handling.VERBS:
                    self.fail(f"Run one {self.solo} alone and observe again", "BATCH")
                self.fail("Run one sweep alone and observe again", "BATCH")
            if self.count > MAX_ITEMS:
                self.fail("Too many actions", "BUDGET")
            if parts is not None:
                parts.append(self.source[start:self.previous_end])
            if not self.token:
                return "".join(output)
            gap = self.source[self.previous_end:self.start]
            if self.token == ".":
                self.take(".")
            elif "\n" not in gap and "\r" not in gap:
                self.fail("Separate complete actions with a dot or newline")


def _checked(source, tree, parts=None):
    check_source(source)
    canonical = _Compact(source, tree).program(parts)
    validate(compile_rcl(canonical), tree)
    return canonical


def expand(source, tree):
    """Return checked canonical source. This never steps a robot or runs driver preflight."""
    return _checked(source, tree)


@dataclass(frozen=True)
class GroupPlan:
    """An opening proposal. Each group needs current capabilities and a fresh driver check before use."""

    canonical: str
    groups: tuple[str, ...]


def group_plan(source, tree):
    """Return outer compact groups only after the entire proposal has passed expansion and validation."""
    parts = []
    canonical = _checked(source, tree, parts)
    return GroupPlan(canonical, tuple(parts))


@dataclass(frozen=True)
class Reply:
    """One client proposal. A finish request does not authorize or certify motion."""

    body: str | None
    canonical: str | None
    finish: bool
    # Derived from the checked body. Keep equality with existing three-argument replies.
    groups: tuple[str, ...] = field(default=(), compare=False)


def read_reply(source, tree):
    """Opt into a final client-only finish() line. Preflight the complete body before use."""
    check_source(source)
    text = source.strip(" \t\r\n")
    if text == "finish()":
        return Reply(None, None, True)
    prefix, newline, last = text.rpartition("\n")
    finish = bool(newline) and last.strip(" \t") == "finish()"
    body = prefix.rstrip(" \t\r\n") if finish else source
    plan = group_plan(body, tree)
    return Reply(body, plan.canonical, finish, plan.groups)
