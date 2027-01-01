"""RCL driver for measured foot placement in unmodified G1 Stand."""

import math

import mujoco
import numpy as np

from ..adapter import Feedback
from ..language import DIRECTIONS, SCENE_PROFILE, RCLError
from .backend import horizontal_frame, reset
from .g1 import G1StandController
from .gait import Stride
from .metrics import Episode

SIDES = ("left", "right")
TICK = 20
LANDING = dict(min_swing_ms=500, settle_ms=200, min_lift_m=.020, max_drift_m=.004)


class G1Steps:
    """Bind one fresh episode. The caller owns the environment and its lifetime."""

    task = "step"

    def __init__(self, env, seed, *, on_tick=None):
        if env.spec.id != "g1-stand-v0" or not math.isclose(env.unwrapped.dt, .020):
            raise ValueError("Expected HumanoidBench G1 Stand at 50 Hz")
        self.env, self.u = env, env.unwrapped
        obs = reset(env, seed)
        self.episode = Episode("stand", self.u, obs, seed, env.spec.max_episode_steps)
        self.controller = G1StandController(self.u, True)
        if (not np.array_equal(self.controller.v[:12], np.arange(6, 18)) or
                not np.array_equal(self.controller.q[:12], np.arange(7, 19)) or
                self.u.model.nv != self.u.model.nu+6):
            raise ValueError("Unexpected G1 leg or floating-base mapping")
        self.on_tick = on_tick
        self._standing = False
        self.stride = None
        self.diagnostics = []

    def sample_feet(self):
        """Observe both world-frame ankle sites and current floor contacts."""
        support = self.episode.support(self.u)
        row = {}
        for side in SIDES:
            row[side + "_m"] = self.u.data.site(side + "_foot").xpos.tolist()
            row[side + "_contact"] = support in (side, "both")
        return row

    def _stable(self):
        return (self.u.robot.head_height() >= 1.20 and self.u.robot.torso_upright() >= .90
                and self.episode.support(self.u) == "both")

    def describe(self):
        u = self.u
        origin = u.data.body("pelvis").xpos
        basis = horizontal_frame(u)
        remaining = 0 if self.episode.done else (self.episode.limit-self.episode.ticks)*TICK
        scene = dict(frame="world", tick=self.episode.ticks, tick_ms=TICK, remaining_ms=remaining,
                     body_origin_m=origin.tolist(), body_yaw_rad=math.atan2(basis[1, 0], basis[0, 0]),
                     head_height_m=float(u.robot.head_height()), sites={}, objects={})
        stand = dict(min_head_m=1.20, min_upright=.90, settle_ms=200, min_ms=1200,
                     max_ms=10000, enabled=True, locks=["body"])
        nodes = [dict(path="body", role="body", state=dict(support=self.episode.support(u)),
                      actions=dict(stand=stand)), dict(path="head", role="head", state={}, actions={})]
        sample = self.sample_feet()
        for side in SIDES:
            path = side + ".foot"
            position = sample[side + "_m"]
            scene["sites"][path] = dict(site=side+"_foot", position_m=position)
            state = dict(contact=sample[side+"_contact"], position_m=(basis.T@(position-origin)).tolist())
            step = dict(enabled=True, locks=["body"], frame="body", directions=["forward", "back"],
                        min_ms=5000, max_ms=5000, default_ms=5000, min_m=.020, max_m=.080,
                        tolerance_m=.006, landing=LANDING.copy())
            if not self._standing or not self._stable():
                step.update(enabled=False, reason="STAND_FIRST")
            elif remaining < step["min_ms"]:
                step.update(enabled=False, reason="INSUFFICIENT_TIME")
            nodes.append(dict(path=side, role="side", state={}, actions={}))
            nodes.append(dict(path=path, role="foot", state=state, actions=dict(step=step)))
        return dict(robot=self.env.spec.id, profile=SCENE_PROFILE, nodes=nodes, scene=scene)

    def preflight(self, program):
        # Predict relative foot spacing, then repeat from actual positions
        # before each group. Advancing the leading foot twice can overreach.
        d = self.u.data
        basis = horizontal_frame(self.u)
        gap = basis.T@(d.site("left_foot").xpos-d.site("right_foot").xpos)
        for i, group in enumerate(program["steps"]):
            for action in group.get("do", []):
                if action["op"] != "step":
                    continue
                if not self._standing or not self._stable():
                    raise RCLError("DISABLED", "Confirm a stable stand first", step=i)
                sign = 1 if action["target"] == "left.foot" else -1
                gap[0] += sign * action["distance_m"] * DIRECTIONS[action["direction"]][0]
                if abs(gap[0]) > .110 or not .20 <= gap[1] <= .29:
                    raise RCLError("UNREACHABLE", "Outside the calibrated stance", step=i)

    def execute(self, group):
        action = group["do"][0] if "do" in group else None
        op = action["op"] if action else "wait"
        duration = action["ms"] if action else group["wait_ms"]
        if op == "step":
            basis = horizontal_frame(self.u)
            delta = basis@np.array(DIRECTIONS[action["direction"]])*action["distance_m"]
            moving = SIDES.index(action["target"].split(".")[0])
            self.stride = Stride(self.controller, moving, delta)
            trace = dict(yaw_rad=math.atan2(basis[1, 0], basis[0, 0]), samples=[self.sample_feet()])

        stable = 0
        for i in range(duration//TICK):
            if self.stride is None:
                command = self.controller.command()
            else:
                command = self.stride.command(i*TICK/1000 if op == "step" else 5.)
            self.episode.update(self.u, *self.env.step(command))
            # Refresh the measurement at the integrated state, after all ten
            # physics substeps. Never overwrite a simulated joint or contact.
            mujoco.mj_forward(self.u.model, self.u.data)
            stable = stable+TICK if self._stable() else 0
            if op == "step":
                self.stride.measure_limits()
                trace["samples"].append(self.sample_feet())
            if self.on_tick is not None:
                self.on_tick(self)
            if self.episode.done:
                break

        elapsed = (i+1)*TICK
        fault = "ABORTED" if self.episode.terminated or elapsed != duration else None
        if op == "stand":
            self._standing = stable >= 200 and not fault
            return Feedback(elapsed, (stable,), fault)
        if op == "step":
            self.diagnostics.append(dict(peak_normalized_command=self.stride.peak_command,
                                         leg_margin_rad=self.stride.min_margin, stable_ms=stable))
            if self.stride.peak_command > 1 or self.stride.min_margin < 0 or stable < LANDING["settle_ms"]:
                self._standing = False
                fault = "ABORTED"
            return Feedback(elapsed, (trace if elapsed == duration else None,), fault)
        return Feedback(elapsed, (), fault)
