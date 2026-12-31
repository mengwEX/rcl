"""MuJoCo door lever as a spring-return switch. The driver sees no desired sequence."""

import hashlib
import math

import numpy as np

from rcl.adapter import Feedback
from rcl.profiles import SCENE_PROFILE
from rcl.sim import backend

from ..report import require
from .signals import (
    APPROACH,
    HIGH,
    HOLDS,
    HORIZON,
    LOW,
    OVERHEAD,
    SETTLE,
    TICK,
    TOLERANCE,
)


def capability():
    return dict(enabled=True, locks=["body"], min_ms=OVERHEAD+HOLDS[0], max_ms=OVERHEAD+HOLDS[-1],
                default_ms=OVERHEAD+HOLDS[0], overhead_ms=OVERHEAD, holds_ms=list(HOLDS),
                tolerance_ms=TOLERANCE, approach_ms=APPROACH, settle_ms=SETTLE, refs=["lever"])


def descendants(model, name):
    ids = {model.body(name).id}
    for i, parent in enumerate(model.body_parentid):
        if parent in ids:
            ids.add(i)
    return ids


class Station:
    def __init__(self, env, robot, seed, calibration, *, lead=None, frames=None, monitored=False,
                 series=False, clock=False, approach_ms=APPROACH):
        backend.reset(env, seed)
        self.env, self.robot, self.u = env, robot, env.unwrapped
        self.frames = frames
        self.monitored = monitored
        self.series = series
        self.clock = clock
        require(type(approach_ms) is int and 600 < approach_ms <= APPROACH and not approach_ms % TICK,
                "Expected an on-grid approach after the ready command")
        self.approach_ms = approach_ms
        self.ticks = 0
        self.terminated = self.truncated = False
        self.lever = self.u.model.body("door_hatch").id
        # H1 has no collision geometry at its hand site. Its terminal link is the forearm.
        tip = "lh_wrist" if robot == "h1hand" else "left_elbow_link"
        self.hand = descendants(self.u.model, tip)
        self.servo = backend.StandController(self.u, True)
        self.active = False
        self.angle = [self.position("door_hatch_hinge")]
        self.door_max = abs(self.position("door_hinge"))
        self.head_min = float(self.u.robot.head_height())
        self.contact = [False]
        self.total = 0.
        self.digest = hashlib.sha256()
        self.lean, wrist, curl, x, y, z = calibration
        require(lead is None or (type(lead) is int and 0 <= lead < HOLDS[0]//TICK), "Unsupported release lead")
        self.lead = lead
        if self.u.model.nu > 19:
            self.servo.control[[15, 20]] = wrist
            for path in self.servo.fingers:
                if path.startswith("left."):
                    self.servo.curl(path, curl)
        self.ready = np.array([x, y, 1.36])
        self.down = np.array([x, y+.035, z])
        require(self.angle[0] < LOW and env.spec.max_episode_steps == HORIZON, "Unexpected lever reset")

    def position(self, name):
        return float(self.u.data.joint(name).qpos[0])

    def apply(self):
        self.servo.lean_m = self.lean*min(1., self.ticks/40)
        action = self.servo.command()
        _, reward, term, trunc, _ = self.env.step(action)
        self.total += float(reward)
        self.ticks += 1
        self.terminated, self.truncated = bool(term), bool(trunc)
        u = self.u
        self.head_min = min(self.head_min, float(u.robot.head_height()))
        self.door_max = max(self.door_max, abs(self.position("door_hinge")))
        self.angle.append(self.position("door_hatch_hinge"))
        self.active = self.angle[-1] > LOW if self.active else self.angle[-1] >= HIGH
        bodies = u.model.geom_bodyid
        touched = any(self.lever in pair and bool(pair & self.hand)
                      for pair in (set(bodies[p.geom]) for p in u.data.contact))
        self.contact.append(touched)
        self.digest.update(np.asarray([*action, *u.data.qpos, *u.data.qvel, touched], dtype="<f8").tobytes())
        if self.frames:
            self.frames(self)
        return self.terminated or self.truncated

    def lost_posture(self):
        return self.head_min < 1.55 or self.door_max >= .1

    def describe(self):
        pos = self.u.robot.left_hand_position().tolist()
        base = self.u.data.body("pelvis").xpos.tolist()
        point = self.u.data.geom("door_hatch_inside").xpos.tolist()
        cap = capability()
        cap["approach_ms"] = self.approach_ms
        if self.series:
            cap["max_presses"] = 2
        if self.monitored:
            cap["contact_window_ms"] = [100, 20]
            if self.lost_posture():
                cap.update(enabled=False, reason="POSTURE")
        nodes = [dict(path="body", role="body", state=dict(position_m=base), actions={}),
                 dict(path="left", role="side", state={}, actions={}),
                 dict(path="left.hand", role="hand", state=dict(position_m=pos, switches={"lever": self.active}),
                      actions=dict(press=cap))]
        remaining = 0 if self.terminated or self.truncated else (HORIZON-self.ticks)*TICK
        rotation = backend.horizontal_frame(self.u)
        scene = dict(frame="world", tick=self.ticks, tick_ms=TICK, remaining_ms=remaining, body_origin_m=base,
                     body_yaw_rad=math.atan2(rotation[1, 0], rotation[0, 0]),
                     head_height_m=float(self.u.robot.head_height()),
                     sites={"left.hand": dict(site="left_hand", position_m=pos)},
                     objects={"lever": dict(role="target", position_m=point)})
        tree = dict(profile=SCENE_PROFILE, robot=self.robot+"-door", nodes=nodes, scene=scene)
        if self.clock:
            tree["wait_remaining"] = True
        return tree

    def preflight(self, program):
        """The instance is calibrated only for a single lever and the two offered holds."""

    def execute(self, group):
        if "wait_ms" in group:
            duration = group["wait_ms"]
            press = None
        else:
            press, = group["do"]
            require(press["op"] == "press" and press["ref"] == "lever", "Unsupported actuator")
            duration = press["ms"]
        samples = [self.active]
        start = self.ticks
        if press:
            hold = press["hold_ms"]//TICK
            onset = self.approach_ms//TICK
            release = onset+hold+(5 if self.lead is None else 12)
            triggered = False
        for i in range(duration//TICK):
            if press:
                if i == 30 or i == release:
                    self.servo.targets["left"] = self.ready
                if i == onset:
                    self.servo.targets["left"] = self.down
            done = self.apply()
            samples.append(self.active)
            if (press and self.lead is not None and i >= onset and i < release
                    and self.active and not triggered):
                triggered = True
                release = min(release, i+1+hold-self.lead)
            if done:
                break
        elapsed = (self.ticks-start)*TICK
        if duration != elapsed:
            return Feedback(elapsed, fault="ABORTED")
        if self.monitored:
            fault = "ABORTED" if self.lost_posture() else None
            values = dict(active_samples=samples, contact_samples=self.contact[start:])
            return Feedback(elapsed, (values,) if press else (), fault)
        return Feedback(elapsed, (samples,) if press else ())

    def trace(self):
        return dict(ticks=self.ticks, lever_rad=self.angle[:], hand_contact=self.contact[:],
                    head_min_m=self.head_min, door_max_rad=self.door_max, door_return=self.total,
                    terminated=self.terminated, truncated=self.truncated, sha256=self.digest.hexdigest())
