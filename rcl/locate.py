"""Hold above a registered point, optionally reobserving once before the fallback."""

import json
import math
import re
from dataclasses import dataclass
from threading import Lock

from .compact import _displacement, expand
from .conformance import check_tree
from .language import RCLError, check_source, compile_rcl
from .move_reference import _same_point, from_move
from .peers import _encode

# The only numeric arguments directly before a duration are the two lengths.
_MM = re.compile(r",([1-9][0-9]{0,5})mm(?=,[1-9][0-9]{0,5}ms\))")
_CALL = re.compile(
    r"([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*)\.above_or_wait_mm\("
    r"([a-z][a-z0-9_]*),([1-9][0-9]{0,5}),([1-9][0-9]{0,5})ms\)"
    r"(?:\.look_once\(([a-z]+),([1-9][0-9]{0,5}),([1-9][0-9]{0,5})ms\))?"
)


def _sample(tree, exposure, calibrated):
    check_tree(tree)
    if not isinstance(exposure, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", exposure):
        raise RCLError("INPUT", "Supply a unique observation identifier")
    if type(calibrated) is not bool or "scene" not in tree:
        raise RCLError("UNOBSERVED", "Supply a world scene and explicit registration state")
    return _encode((tree, exposure, calibrated))


@dataclass(frozen=True)
class Step:
    kind: str
    source: str


@dataclass(frozen=True)
class _Point:
    path: str
    name: str
    height: int
    ms: int
    look: str | None

    def choose(self, tree, calibrated, *, first):
        target = tree["scene"]["objects"].get(self.name) if calibrated else None
        if target is not None:
            if target["role"] != "target":
                raise RCLError("ROLE", "Use a measured target point")
            step = Step("above", f"{self.path}.offset_mm({self.name},0,0,{self.height},{self.ms}ms)")
        elif first and calibrated and self.look:
            step = Step("look", self.look)
        else:
            step = Step("wait", f"wait_ms({self.ms})")
        expand(step.source, tree)
        return step


def _parse(source, tree, checked):
    check_source(source)
    match = _CALL.fullmatch(source)
    if not match:
        raise RCLError("SYNTAX", "Offer one above_or_wait_mm with at most one look_once")
    path, name, height, ms, direction, distance, travel = match.groups()
    node = next((n for n in tree["nodes"] if n["path"] == path), None)
    reach = node and node["actions"].get("reach")
    if not reach or not reach["enabled"] or node["role"] not in ("hand", "tool"):
        raise RCLError("DISABLED", "An enabled hand or tool reach is required")
    if not reach["min_ms"] <= int(ms) <= reach["max_ms"]:
        raise RCLError("LIMIT", "Time outside the reach range")
    wait = f"wait_ms({ms})"
    if wait not in checked:
        expand(wait, tree)
        checked.add(wait)
    look = None
    if direction is not None:
        look = f"{path}.move_mm({direction},{distance},{travel}ms)"
        if look not in checked:
            action = compile_rcl(expand(look, tree))["steps"][0]["do"][0]
            if action["frame"] != "body" or action["distance_m"] <= node["actions"]["move"]["tolerance_m"]:
                raise RCLError("PRECONDITION", "Require a distinguishable body-axis movement")
            checked.add(look)
    return _Point(path, name, int(height), int(ms), look)


class Request:
    """Single-use selection for one host request. The host retains the object and issues commands."""

    def __init__(self, tree, choices, *, request_id, exposure, calibrated):
        self._opening = _sample(tree, exposure, calibrated)
        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", request_id):
            raise RCLError("INPUT", "Supply the original request ID")
        if not isinstance(choices, (list, tuple)) or not 1 <= len(choices) <= 256:
            raise RCLError("BUDGET", "Supply 1 to 256 authorized calls")
        # The mark names and heights can vary across hundreds of choices
        # sharing just a few exact wait or look commands on this snapshot.
        checked = set()
        self._options = {s: _parse(s, tree, checked) for s in choices}
        if len(self._options) != len(choices):
            raise RCLError("AMBIGUOUS", "Duplicate point request")
        self._request = request_id
        self._lock = Lock()
        self._selected = False
        self._pending = None
        self._resolution = None

    @property
    def choices(self):
        return tuple(self._options)

    def describe(self):
        """Show literal tools and suffixes. Advertise only combinations in the grant."""
        templates, targets, heights, times = set(), set(), set(), set()
        for source, point in self._options.items():
            suffix = source.partition(")")[2]
            templates.add(f"{point.path}.above_or_wait_mm(TARGET,HEIGHT_MM,TIME){suffix}")
            targets.add(point.name)
            heights.add(point.height)
            times.add(point.ms)
        # Each accepted source has exactly one spelling for these four
        # fields. The options are distinct, so equality proves full coverage.
        if len(templates) * len(targets) * len(heights) * len(times) != len(self._options):
            return {"calls": sorted(self._options)}
        return {"templates": sorted(templates), "TARGET": sorted(targets),
                "HEIGHT_MM": sorted(heights), "TIME": [f"{ms}ms" for ms in sorted(times)]}

    def match_mm(self, answer):
        """Resolve optional mm suffixes against this grant. Does not reserve or execute a step."""
        check_source(answer)
        line = _MM.sub(r",\1", answer.strip(" \t\r\n"))
        if line not in self._options:
            raise RCLError("SCOPE", "Expected one offered point request with optional mm suffixes")
        return line

    def _remember(self, point, step, *, calibrated, after_look):
        state = "uncalibrated" if not calibrated else "located" if step.kind == "above" else "unlocated"
        self._resolution = step, {
            "target": point.name,
            "observation": state,
            "after_look": after_look,
            "branch": step.kind,
            "command": step.source,
        }
        return step

    def explain(self, step):
        """Describe the branch just selected. This is never an execution receipt."""
        with self._lock:
            if self._resolution is None or self._resolution[0] is not step:
                raise RCLError("STALE", "Use the current resolution from this request")
            return dict(self._resolution[1])

    def select(self, answer, tree, *, exposure, calibrated):
        """Return a single checked compact call. Never dispatch or speculate past a look."""
        check_source(answer)
        if self._opening != _sample(tree, exposure, calibrated):
            raise RCLError("STALE", "The opening observation changed")
        point = self._options.get(answer.strip(" \t\r\n"))
        if point is None:
            raise RCLError("SCOPE", "Choose exactly one authorized point request")
        with self._lock:
            if self._selected:
                raise RCLError("STALE", "This request already selected an action")
            self._selected = True
            step = point.choose(tree, calibrated, first=True)
            if step.kind == "look":
                remaining = tree["scene"]["remaining_ms"]
                move = compile_rcl(expand(step.source, tree))["steps"][0]["do"][0]
                if remaining is not None and move["ms"] + point.ms > remaining:
                    raise RCLError("LIMIT", "No time for the second decision")
                self._pending = point
            return self._remember(point, step, calibrated=calibrated, after_look=False)

    def _next(self, tree, exposure, calibrated, verify):
        _sample(tree, exposure, calibrated)
        before, previous, _ = json.loads(self._opening)
        if (exposure == previous or tree["snapshot"] == before["snapshot"]
                or any(before.get(k) != tree.get(k) for k in ("robot", "profile", "instruction_revision"))):
            raise RCLError("STALE", "Require a fresh observation of the same instruction and robot")
        with self._lock:
            point = self._pending
            if point is None:
                raise RCLError("STALE", "No outstanding look on this request")
            verify(before, point)
            self._pending = None
            self._resolution = None
            step = point.choose(tree, calibrated, first=False)
            return self._remember(point, step, calibrated=calibrated, after_look=True)

    def after_look(self, tree, *, exposure, calibrated, receipt):
        """For a standard compact driver, require the verified measurement for the one allowed look."""
        def verify(before, point):
            from_move(before, point.look, receipt, tree, request_id=self._request)

        return self._next(tree, exposure, calibrated, verify)

    def after_tracking(self, tree, *, exposure, calibrated, windows):
        """For a streaming driver, the trusted host supplies its already verified control windows.

        Do not accept windows from a model. Check their binding and timing here and remeasure
        the endpoint independently from the two world sites, even when every window tracked.
        """
        def verify(before, point):
            move = compile_rcl(expand(point.look, before))["steps"][0]["do"][0]
            if not isinstance(windows, (list, tuple)) or not 1 <= len(windows) <= move["ms"]:
                raise RCLError("FEEDBACK_LOST", "Missing control windows")
            elapsed = 0
            tick = before["scene"]["tick_ms"]
            for step in windows:
                if not isinstance(step, dict):
                    raise RCLError("FEEDBACK_LOST", "Invalid control window")
                ms = step.get("ms")
                expected = {"request_id": self._request, "before": before["snapshot"], "source": point.look,
                            "start_ms": elapsed, "ms": ms, "result": "tracked"}
                if type(ms) is not int or ms <= 0 or ms % tick or _encode(step) != _encode(expected):
                    raise RCLError("FEEDBACK_LOST", "Unrelated, missing or unsuccessful window")
                elapsed += ms
            if (elapsed != move["ms"] or tree["scene"]["tick_ms"] != tick
                    or (tree["scene"]["tick"] - before["scene"]["tick"]) * tick != elapsed):
                raise RCLError("FEEDBACK_LOST", "Unexpected tracking interval")
            node, start, end = _same_point(before, tree, point.path)
            delta = _displacement(before["scene"]["body_yaw_rad"], move["direction"], str(move["distance_m"]))
            target = [p + float(d) for p, d in zip(start, delta, strict=True)]
            if math.dist(target, end) > node["actions"]["move"]["tolerance_m"]:
                raise RCLError("FEEDBACK_LOST", "Measured endpoint missed the look target")

        return self._next(tree, exposure, calibrated, verify)
