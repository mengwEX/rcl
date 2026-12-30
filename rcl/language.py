"""Parser for the bounded RCL text format. No host-language evaluation."""

import math
import re
from decimal import Decimal
from typing import NoReturn

from .pose import unit
from .profiles import PROFILE as PROFILE
from .profiles import SCENE_PROFILE as SCENE_PROFILE
from .profiles import operations

MAX_BYTES = 16_384
MAX_ITEMS = 32
MAX_WIDTH = 4
MAX_MS = 10_000
DIRECTIONS = {
    "forward": (1, 0, 0), "back": (-1, 0, 0),
    "left": (0, 1, 0), "right": (0, -1, 0),
    "up": (0, 0, 1), "down": (0, 0, -1),
}
LENGTH = {"m": 1, "cm": 0.01, "mm": 0.001}
ANGLE = {"rad": 1, "deg": math.pi / 180}
TOKEN = re.compile(
    r'[ \r\t\n]+|//[^\r\n]*|"[a-z0-9./_]+"|[a-z][a-z0-9_]*|'
    r'-?[0-9]+(?:\.[0-9]+)?(?:[a-z]+|%)?|[.,()]'
)
NAME = re.compile(r"[a-z][a-z0-9_]*")
QUANTITY = re.compile(r"(-?[0-9]{1,6}(?:\.[0-9]{1,6})?)([a-z]+|%)")


class RCLError(ValueError):
    """Structured diagnostic shared by the parser, checker and mock runtime."""

    def __init__(self, code, message, *, diagnostic=None, **where):
        super().__init__(message)
        self.detail = {"code": code, "message": message, **where}
        self.diagnostic = diagnostic


def budget(steps):
    count = elapsed = 0
    for i, step in enumerate(steps):
        if "do" in step:
            actions = step["do"]
            if not 1 <= len(actions) <= MAX_WIDTH:
                raise RCLError("BUDGET", "Expected 1..4 actions in a group", step=i)
            count += sum(len(a["points"]) if a["op"] == "path" else 1 for a in actions)
            elapsed += max(a["ms"] for a in actions)
        else:
            count += 1
            elapsed += step["wait_ms"]
        if count > MAX_ITEMS or elapsed > MAX_MS:
            raise RCLError("BUDGET", "Exceeded 32 items or 10000 ms", step=i)
    return elapsed


class _Parser:
    lexer = TOKEN

    def __init__(self, source):
        self.source = source
        self.offset = 0
        self.advance()

    def fail(self, message, code="SYNTAX", *, diagnostic=None) -> NoReturn:
        prefix = self.source[:self.start].replace("\r\n", "\n").replace("\r", "\n")
        line = prefix.count("\n") + 1
        col = len(prefix) - prefix.rfind("\n")
        raise RCLError(code, message, line=line, column=col, diagnostic=diagnostic)

    def parallel_separator(self):
        """Keep the original error. A preview may explain the two possible intentions."""
        if self.token == ")":
            self.fail("Expected ',', got ')'", diagnostic=dict(
                rule="PARALLEL_WIDTH", actual=1, minimum=2, maximum=MAX_WIDTH,
                message="For one requested action, write the call directly. For simultaneous actions, "
                        "put every requested independent call in the same parallel group. Check the instruction."))
        self.take(",")

    def advance(self):
        while True:
            self.start = self.offset
            if self.start == len(self.source):
                self.token = ""
                return
            match = self.lexer.match(self.source, self.start)
            if not match:
                self.fail("Unexpected character")
            self.offset = match.end()
            self.token = match.group()
            if not self.token.isspace() and not self.token.startswith("//"):
                return

    def take(self, expected=None):
        value = self.token
        if expected is not None and value != expected:
            self.fail(f"Expected {expected!r}, got {value or 'EOF'!r}")
        self.advance()
        return value

    def name(self, choices=None):
        if not NAME.fullmatch(self.token):
            self.fail("Expected an identifier")
        if choices is not None and self.token not in choices:
            self.fail(f"Expected one of {', '.join(choices)}")
        return self.take()

    def quantity(self, units, *, signed=False):
        match = QUANTITY.fullmatch(self.token)
        if not match or match[2] not in units:
            self.fail(f"Expected number with unit {', '.join(units)}", "UNIT")
        value = float(Decimal(match[1]) * Decimal(str(units[match[2]])))
        if units is LENGTH and not signed and value <= 0:
            self.fail("Distance must be positive", "RANGE")
        if units is ANGLE and not 0 < abs(value) <= math.pi:
            self.fail("Expected a nonzero angle within ±180deg", "RANGE")
        if match[2] == "%" and not 0 <= value <= 1:
            self.fail("Expected 0%..100%", "RANGE")
        self.advance()
        return value

    def duration(self):
        if not re.fullmatch(r"[0-9]{1,6}ms", self.token):
            self.fail("Expected integer milliseconds", "UNIT")
        value = int(self.token[:-2])
        if not 1 <= value <= MAX_MS:
            self.fail("Expected 1..10000ms", "RANGE")
        self.advance()
        return value

    def xyz(self):
        values = []
        for _ in range(3):
            values.append(self.quantity(LENGTH, signed=True))
            self.take(",")
        return values

    def pose(self, action):
        action["position_m"] = self.xyz()
        self.take("xyzw")
        self.take("(")
        q = []
        for i in range(4):
            if i:
                self.take(",")
            if not re.fullmatch(r"-?[0-9]{1,6}(?:\.[0-9]{1,6})?", self.token):
                self.fail("Expected a decimal quaternion component", "UNIT")
            q.append(float(self.take()))
        self.take(")")
        self.take(",")
        self.take("world")
        try:
            action.update(frame="world", orientation_xyzw=unit(q))
        except ValueError as exc:
            self.fail(str(exc), "RANGE")

    def path(self, action):
        self.take("world")
        self.take(",")
        points = []
        while True:
            final = self.token == "to" and bool(points)
            self.take("to" if final else "via")
            self.take("(")
            point = {"position_m": self.xyz(), "ms": self.duration()}
            self.take(")")
            points.append(point)
            if len(points) > 8:
                self.fail("Paths have at most 8 points", "BUDGET")
            if final:
                break
            self.take(",")
        self.take(")")
        action.update(frame="world", points=points, ms=sum(p["ms"] for p in points))
        return action

    def reach(self, action):
        action["frame"] = "world"
        if NAME.fullmatch(self.token):
            action["ref"] = self.name()
        else:
            action["position_m"] = self.xyz()
            self.take("world")
        self.take(",")
        action["mode"] = "track"
        if self.token == "linear":
            self.take("linear")
            self.take(",")
            action["mode"] = "linear"

    def go(self, action):
        action["frame"] = "world"
        if NAME.fullmatch(self.token):
            action["ref"] = self.name()
            return
        xy = []
        for _ in range(2):
            xy.append(self.quantity(LENGTH, signed=True))
            self.take(",")
        self.take("world")
        action["xy_m"] = xy

    def action(self):
        path = [self.name()]
        while self.token == ".":
            self.take(".")
            path.append(self.name())
        if len(path) < 2:
            self.fail("Expected target.operation")
        op = path.pop()
        if op not in self.ops:
            self.fail(f"Unknown operation {op!r} for this profile", "OP")
        self.take("(")
        action = {"target": ".".join(path), "op": op}
        if op in ("move", "step"):
            action["direction"] = self.name(DIRECTIONS)
            self.take(",")
            action["distance_m"] = self.quantity(LENGTH)
            self.take(",")
            action["frame"] = self.name(("body", "hand"))
        elif op == "rotate":
            action["axis"] = self.name(("x", "y", "z"))
            self.take(",")
            action["angle_rad"] = self.quantity(ANGLE)
            self.take(",")
            action["frame"] = self.name(("body", "hand"))
        elif op == "curl":
            action["fraction"] = self.quantity({"%": 0.01})
        elif op == "pose":
            self.pose(action)
        elif op == "path":
            return self.path(action)
        elif op == "reach":
            self.reach(action)
        elif op == "go":
            self.go(action)
        elif op == "press":
            action["ref"] = self.name()
            self.take(",")
            action["hold_ms"] = self.duration()
        elif op not in ("stand", "clamp"):
            self.fail(f"Unknown operation {op!r}", "OP")
        if op not in ("reach", "stand", "clamp"):
            self.take(",")
        action["ms"] = self.duration()
        self.take(")")
        return action

    def step(self):
        self.take(".")
        if self.token == "wait":
            self.take("wait")
            self.take("(")
            ms = self.duration()
            self.take(")")
            return {"wait_ms": ms}
        if self.token != "parallel":
            return {"do": [self.action()]}
        self.take("parallel")
        self.take("(")
        actions = [self.action()]
        self.parallel_separator()
        actions.append(self.action())
        while self.token == ",":
            self.take(",")
            actions.append(self.action())
        self.take(")")
        return {"do": actions}

    def program(self):
        self.take("rcl")
        self.take("(")
        self.ops = operations(self.token[1:-1]) if self.token.startswith('"') else frozenset()
        if not self.ops:
            self.fail("Unsupported RCL profile or version", "PROFILE")
        self.profile = self.take()[1:-1]
        self.take(")")
        steps = [self.step()]
        while self.token:
            steps.append(self.step())
        budget(steps)
        return {"profile": self.profile, "steps": steps}


def check_source(source):
    if not isinstance(source, str):
        raise RCLError("INPUT", "Expected UTF-8 source text")
    try:
        size = len(source.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise RCLError("INPUT", "Invalid UTF-8 text") from exc
    if size > MAX_BYTES:
        raise RCLError("BUDGET", "Source exceeds 16384 bytes")


def compile_rcl(source):
    check_source(source)
    return _Parser(source).program()
