"""Small, synchronous driver interface for RCL hosts. No hardware transport."""

import math
from collections.abc import Callable
from contextlib import AbstractContextManager
from copy import deepcopy
from dataclasses import dataclass
from typing import Protocol
from uuid import uuid4

from . import landing, press
from .clamp import measure_stall
from .conformance import check_tree
from .language import DIRECTIONS, RCLError
from .pose import angle
from .pose import unit as unit_quaternion
from .session import Session


@dataclass(frozen=True)
class Feedback:
    """One group of measurements in source order. See docs/ADAPTER.md."""

    elapsed_ms: int
    actuals: tuple = ()
    fault: str | None = None


class Driver(Protocol):
    def describe(self) -> dict:
        """Return a coherent capability tree without a snapshot token."""
        ...

    def preflight(self, program: dict) -> None:
        """Check local constraints without dispatch. Raise RCLError on rejection."""
        ...

    def execute(self, group: dict) -> Feedback:
        """Start an entire group, hold shorter members and measure at group end."""
        ...


class StreamingDriver(Driver, Protocol):
    def move_stream(self, group: dict) -> AbstractContextManager[Callable[[], Feedback]]:
        """Yield one synchronized advance function. Each reading is cumulative from group start."""
        ...


def _vector(x, length):
    if not isinstance(x, (list, tuple)) or len(x) != length or not all(
            type(v) in (float, int) and math.isfinite(v) for v in x):
        raise ValueError("Invalid measured vector")
    return list(x)


def _report(step, action, cap, scene, value):
    """Use requested goals and measured effects. A driver cannot self-award success."""
    op = action["op"]
    extra = {}
    if op == "step" and "landing" in cap:
        return landing.report(step, action, cap, scene["tick_ms"], value)
    if op in ("move", "step"):
        unit, tolerance = "m", cap["tolerance_m"]
        goal = [v * action["distance_m"] for v in DIRECTIONS[action["direction"]]]
    elif op == "pose":
        goal = {k: action[k] for k in ("position_m", "orientation_xyzw")}
        tolerance = dict(m=cap["tolerance_m"], rad=cap["tolerance_rad"])
        actual = error = None
        passed = False
        if value is not None:
            actual = dict(position_m=_vector(value["position_m"], 3),
                          orientation_xyzw=unit_quaternion(value["orientation_xyzw"]))
            error = dict(m=math.dist(goal["position_m"], actual["position_m"]),
                         rad=angle(goal["orientation_xyzw"], actual["orientation_xyzw"]))
            passed = all(error[k] <= tolerance[k] for k in ("m", "rad"))
        return dict(step=step, action=action, goal=goal, actual=actual, unit="pose", error=error,
                    tolerance=tolerance, status="succeeded" if passed else "failed")
    elif op == "go":
        goal = scene["objects"][action["ref"]]["position_m"][:2] if "ref" in action else action["xy_m"]
        unit, tolerance = "m", cap["tolerance_m"]
    elif op == "reach":
        unit, tolerance = "m", cap["tolerance_m"]
        goal = (scene["objects"][action["ref"]]["position_m"] if "ref" in action
                else action["position_m"])
    elif op == "path":
        unit, tolerance = "m", cap["tolerance_m"]
        goal = action["points"][-1]["position_m"]
    elif op == "rotate":
        unit, tolerance = "rad", cap["tolerance_rad"]
        half = action["angle_rad"] / 2
        goal = [0.0, 0.0, 0.0, math.cos(half)]
        goal["xyz".index(action["axis"])] = math.sin(half)
    elif op == "curl":
        goal, unit, tolerance = action["fraction"], "fraction", cap["tolerance_fraction"]
    elif op == "press":
        return press.report(step, action, cap, scene["tick_ms"], value)
    elif op == "clamp":
        goal, unit, tolerance = cap["settle_ms"], "ms", 0
        if value is not None:
            value, extra["gap_samples_m"] = measure_stall(value, action["ms"], scene["tick_ms"], cap)
    else:
        goal, unit, tolerance = cap["settle_ms"], "ms", 0

    actual, error = value, None
    if value is not None:
        if op == "path":
            # The driver must stop on a missed via point. Check its measurements.
            points, samples = action["points"], []
            if not 1 <= len(value) <= len(points):
                raise ValueError("Incorrect path measurement count")
            for i, (point, sample) in enumerate(zip(points, value)):
                actual = _vector(sample["actual_m"], 3)
                ms = sample["elapsed_ms"]
                if type(ms) is not int or not 0 <= ms <= point["ms"]:
                    raise ValueError("Invalid path timing")
                dist = math.dist(point["position_m"], actual)
                samples.append(dict(index=i, actual_m=actual, error_m=dist, elapsed_ms=ms))
            extra["measurements"] = samples
        if unit == "m":
            actual = _vector(actual, 2 if op == "go" else 3)
            error = math.dist(goal, actual)
        elif unit == "rad":
            actual = _vector(value, 4)
            norm = math.hypot(*actual)
            if abs(norm - 1) > 1e-6:
                raise ValueError("Expected a unit quaternion")
            dot = sum(x*y for x, y in zip(goal, actual)) / norm
            error = 2 * math.acos(min(1.0, abs(dot)))
        elif unit == "fraction":
            if type(value) not in (int, float) or not 0 <= value <= 1:
                raise ValueError("Invalid closure feedback")
            error = abs(goal - value)
        else:
            if type(value) is not int or not 0 <= value <= action["ms"]:
                raise ValueError("Invalid stable duration")
            error = max(0, goal - actual)
    return dict(step=step, action=action, goal=goal, actual=actual, unit=unit, error=error,
                tolerance=tolerance, status="succeeded" if error is not None and error <= tolerance
                else "failed", **extra)


class Adapter(Session):
    """Bind a trusted driver to a single-writer observe/check/run session."""

    def __init__(self, driver: Driver):
        self.driver = driver
        self.last_fault = None
        self._bind(self._read(uuid4().hex))

    def _read(self, token):
        tree = deepcopy(self.driver.describe())
        if "instruction_revision" in tree:
            raise ValueError("The host owns the instruction revision")
        tree["snapshot"] = token
        check_tree(tree)
        if (any("revision_tick_ms" in cap for n in tree["nodes"] for cap in n["actions"].values())
                and not callable(getattr(self.driver, "move_stream", None))):
            raise ValueError("Streamed moves require a move_stream implementation")
        return tree

    def _disable(self, exc):
        self.last_fault = exc
        self._tree["snapshot"] = uuid4().hex
        for node in self._nodes.values():
            for cap in node["actions"].values():
                cap.update(enabled=False, reason="FEEDBACK_LOST")

    def _refresh(self, *, new_token):
        if self.last_fault is not None:
            return
        try:
            tree = self._read(self._tree["snapshot"])
            if (tree["robot"], tree["profile"]) != (self._tree["robot"], self._tree["profile"]):
                raise ValueError("Device identity changed within a session")
            if tree != self._tree:
                if new_token:
                    tree["snapshot"] = uuid4().hex
                self._tree = tree
                self._nodes = {node["path"]: node for node in tree["nodes"]}
        except Exception as exc:
            self._disable(exc)

    def observe(self):
        self._refresh(new_token=True)
        return super().observe()

    def _prepare(self, snapshot, source, syntax):
        self._refresh(new_token=True)
        if self.last_fault is not None:
            raise RCLError("FEEDBACK_LOST", "Resolve driver fault and start a new session")
        return super()._prepare(snapshot, source, syntax)

    def _preflight(self, program, planned_ms):
        try:
            self.driver.preflight(deepcopy(program))
        except RCLError:
            raise
        except Exception as exc:
            self._disable(exc)
            raise RCLError("FEEDBACK_LOST", "Driver preflight unavailable") from exc

    def _stream(self, group, step, duration, scene, caps, result):
        tick = scene["tick_ms"]
        last, reports = None, []
        with self.driver.move_stream(deepcopy(group)) as advance:
            for elapsed in range(tick, duration + 1, tick):
                if self._instruction_changed():
                    return last, reports, True
                sample = advance()
                if (not isinstance(sample, Feedback) or type(sample.elapsed_ms) is not int
                        or sample.elapsed_ms != elapsed or len(sample.actuals) != len(caps)
                        or any(v is None for v in sample.actuals)):
                    raise ValueError("Missing or mistimed move sample")
                result["elapsed_ms"] += tick
                reports = [_report(step, a, cap, scene, value)
                           for a, cap, value in zip(group["do"], caps, sample.actuals, strict=True)]
                last = sample
                if sample.fault:
                    break
        if last is None or (not last.fault and last.elapsed_ms != duration):
            raise ValueError("Move stream ended without a complete reading")
        return last, reports, False

    def _execute_step(self, step, group, result):
        actions = group.get("do", [])
        duration = max((a["ms"] for a in actions), default=group.get("wait_ms"))
        scene = self._tree.get("scene")
        caps = [self._nodes[a["target"]]["actions"][a["op"]] for a in actions]
        # Recheck local geometry once preceding groups have moved the device.
        try:
            self._preflight(dict(profile=self._tree["profile"], steps=[group]), duration)
        except RCLError as exc:
            exc.detail["step"] = step
            raise
        self._admit_group(step, result)
        reports = []
        stream = self._stream_moves(actions)
        superseded = False
        try:
            if stream:
                feedback, reports, superseded = self._stream(group, step, duration, scene, caps, result)
            else:
                feedback = self.driver.execute(deepcopy(group))
                if not isinstance(feedback, Feedback) or len(feedback.actuals) != len(actions):
                    raise ValueError("Expected one measurement per action")
                if type(feedback.elapsed_ms) is not int or feedback.elapsed_ms < 0:
                    raise ValueError("Invalid driver duration")
                result["elapsed_ms"] += feedback.elapsed_ms
                for a, cap, value in zip(actions, caps, feedback.actuals):
                    reports.append(_report(step, a, cap, scene, value))
            gaps = [(r["action"]["target"], r["gap_samples_m"]) for r in reports if "gap_samples_m" in r]
            for target, samples in gaps:
                if samples[0] != self._nodes[target]["state"]["gap_m"]:
                    raise ValueError("Clamp onset does not match the measured aperture")
            switches = [(r["action"]["target"], r["action"]["ref"], r["active_samples"])
                        for r in reports if "active_samples" in r]
            for target, ref, samples in switches:
                if samples[0] != self._nodes[target]["state"]["switches"][ref]:
                    raise ValueError("Press onset differs from the switch observation")
            traces = [r["foot_trace"] for r in reports if "foot_trace" in r]
            for trace in traces:
                landing.check_boundary(trace, self._tree, start=True)
            self._refresh(new_token=False)
            for trace in traces:
                landing.check_boundary(trace, self._tree, start=False)
            if stream or traces or len(switches) == 2:
                elapsed = 0 if feedback is None else feedback.elapsed_ms
                if (self._tree["scene"]["tick_ms"] != scene["tick_ms"] or
                        self._tree["scene"]["tick"] != scene["tick"] + elapsed // scene["tick_ms"]):
                    raise ValueError("Motion clock disagrees with the observed scene")
            for target, ref, samples in switches:
                if samples[-1] != self._nodes[target]["state"]["switches"][ref]:
                    raise ValueError("Press result differs from the switch observation")
            for report in reports:
                if report["action"]["op"] == "go" and report["actual"] != self._tree["scene"]["body_origin_m"][:2]:
                    raise ValueError("Base feedback differs from the measured body origin")
            for target, samples in gaps:
                if samples[-1] != self._nodes[target]["state"]["gap_m"]:
                    raise ValueError("Clamp result does not match the measured aperture")
            if self.last_fault is not None or any(r["actual"] is None for r in reports):
                raise ValueError("Incomplete feedback")
        except Exception as exc:
            # Execution may already have started. Cache this failure so that a
            # retry cannot dispatch an ambiguous command a second time.
            self._disable(exc)
            for report in reports:
                report["status"] = "failed"
            result["reports"].extend(reports)
            for i in range(len(reports), len(actions)):
                result["reports"].append(_report(step, actions[i], caps[i], scene, None))
            raise RCLError("FEEDBACK_LOST", "Driver feedback unavailable", step=step) from exc
        result["reports"].extend(reports)
        if superseded:
            if not reports:
                self._admit_group(step, result)
            for report in reports:
                report["status"] = "interrupted"
            result["status"] = "interrupted"
            raise RCLError("STALE", "Instruction changed during movement", step=step)
        for report, cap in zip(reports, caps):
            action = report["action"]
            if action["op"] == "step":
                landed = self._nodes.get(action["target"], {}).get("state", {}).get("contact")
                if not landed or self._nodes["body"]["state"].get("support") != "both":
                    report["status"] = "failed"
                    raise RCLError("ABORTED", "Could not verify landing", step=step)
            if action["op"] == "path":
                samples = report["measurements"]
                for sample in samples[:len(action["points"])-1]:
                    if sample["error_m"] > cap["max_via_error_m"]:
                        report["status"] = "failed"
                        raise RCLError("PATH_DEVIATION", "Missed via point",
                                       step=step, point=sample["index"])
                if (len(samples) != len(action["points"]) or
                        any(s["elapsed_ms"] != p["ms"] for s, p in zip(samples, action["points"]))):
                    report["status"] = "failed"
                    raise RCLError("ABORTED", "Path incomplete", step=step)
        if feedback.fault or feedback.elapsed_ms != duration:
            for report in reports:
                report["status"] = "failed"
            code = "TIMEOUT" if feedback.elapsed_ms > duration or feedback.fault == "TIMEOUT" else "ABORTED"
            raise RCLError(code, "Driver stopped or missed the group duration", step=step)
        if len(switches) == 2 and all(r["status"] == "succeeded" for r in reports):
            if press.skew_ms(*reports, scene["tick_ms"]) > min(cap["pair_skew_ms"] for cap in caps):
                for report in reports:
                    report["status"] = "failed"
                raise RCLError("OUT_OF_TOLERANCE", "Switch activation or release skew exceeded the pair limit",
                               step=step)
