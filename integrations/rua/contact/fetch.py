"""RCL adapter for the public Gymnasium-Robotics Fetch actions and observations."""

import io
import math

import numpy as np

from rcl.adapter import Feedback
from rcl.language import DIRECTIONS
from rcl.profiles import ARM_PROFILE, CONTACT_PROFILE

from .fetch_limits import preflight

TICK = 40
HORIZON = 50
ENVIRONMENTS = {"pick": "FetchPickAndPlace-v4", "push": "FetchPush-v4", "slide": "FetchSlide-v4"}
LOW, HIGH = [0.77, 0.32, 0.398], [1.75, 1.18, 0.96]


def environment(task):
    import gymnasium as gym
    import gymnasium_robotics

    gym.register_envs(gymnasium_robotics)
    return gym.make(ENVIRONMENTS[task], render_mode="rgb_array", width=480, height=480)


def image(env):
    from PIL import Image
    buffer = io.BytesIO()
    Image.fromarray(env.render()).save(buffer, format="PNG")
    return buffer.getvalue()


class Recorder:
    """Evaluation side only. The driver cannot ask about contact, rewards or success."""

    def __init__(self, env, seed, frames=None):
        self.env, self.seed, self.frames = env, seed, frames
        u = env.unwrapped
        if not math.isclose(u.dt*1000, TICK) or env.spec.max_episode_steps != HORIZON:
            raise ValueError("Unexpected Fetch clock")
        self.fingers = [u.model.geom(f"robot0:{side}_gripper_finger_link").id for side in ("l", "r")]
        self.object_id = u.model.geom("object0").id
        self.start, _ = env.reset(seed=seed)
        self.log = []

    def step(self, control):
        if len(self.log) >= HORIZON:
            raise ValueError("Episode already finished")
        obs, reward, terminated, truncated, info = self.env.step(control)
        pairs = self.env.unwrapped.data.contact.geom
        contacts = {int(other) for pair in pairs for obj, other in (pair, pair[::-1]) if obj == self.object_id}
        self.log.append(dict(action=control.tolist(), block=obs["achieved_goal"].tolist(),
                             hand=obs["observation"][:3].tolist(), fingers=obs["observation"][9:11].tolist(),
                             contact=[i in contacts for i in self.fingers], success=bool(info["is_success"]),
                             reward=float(reward)))
        if terminated or truncated != (len(self.log) == HORIZON):
            raise ValueError("Unexpected Fetch episode boundary")
        if self.frames:
            self.frames(self.env, self.log[-1])
        return obs

    def finish(self, driver):
        # Keep issuing zero Cartesian displacement and maintain the previous jaw request.
        # No later targeting, grasp, release, correction, reward or reference enters this hold.
        used = driver.tick
        while driver.tick < HORIZON:
            driver.step(driver.position.copy())
        return dict(start=self.start["achieved_goal"].tolist(), goal=self.start["desired_goal"].tolist(),
                    used=used, ticks=self.log)


class Driver:
    """Feedback is computed only from observation and desired_goal from Gymnasium."""

    def __init__(self, obs, step, *, gripper=True, sweep=None, approach=None, clamp=False, defaults=None,
                 handling=None, quoted_names=False):
        self.apply = step
        self.tick = 0
        self.gripper = gripper
        self.sweep = sweep
        self.approach = approach
        self.clamp = clamp
        self.handling = handling
        self.quoted_names = quoted_names
        if clamp and not gripper:
            raise ValueError("A blocked gripper cannot offer a clamp action")
        self.defaults = defaults or {}
        self.update(obs)
        self.jaw = self.fraction

    def update(self, obs):
        v = obs["observation"]
        self.position = v[:3].copy()
        self.objects = dict(block=v[3:6].copy(), goal=obs["desired_goal"].copy())
        self.gap = float(v[9]+v[10])
        self.fraction = float(np.clip(1-self.gap/0.100, 0, 1))

    def aperture(self):
        # Soft joint limits can slightly overshoot the physical jaw stops.
        return float(np.clip(self.gap, 0., 0.100))

    def step(self, position):
        # Fetch maps each unit command to a 50 mm Cartesian target increment.
        # The driver uses the bounded command range and measured free travel.
        delta = (np.asarray(position)-self.position)*24
        grip = 0 if not self.gripper else (1-self.jaw)*0.05-self.gap/2
        self.update(self.apply(np.clip(np.r_[delta, grip], -1, 1).astype(np.float32)))
        self.tick += 1

    def describe(self):
        common = dict(enabled=True, min_ms=80, max_ms=640, locks=["tool"], tolerance_m=0.010)
        bounds = dict(frame="world", low_m=list(LOW), high_m=list(HIGH))
        reach = dict(common, **bounds, modes=["track", "linear"])
        actions = dict(move=dict(common, frame="body", directions=list(DIRECTIONS), max_m=0.40), reach=reach)
        if self.sweep is not None or self.approach is not None:
            actions["path"] = dict(common, **bounds, max_ms=2000, min_segment_ms=80,
                                   max_points=8, max_via_error_m=0.030)
            if self.sweep is not None:
                actions["path"]["sweep"] = self.sweep
            if self.approach is not None:
                actions["path"]["approach"] = self.approach
        pos = self.position.tolist()
        nodes = [dict(path="body", role="body", state={}, actions={}),
                 dict(path="tool", role="tool", state=dict(position_m=pos), actions=actions)]
        if self.handling is not None:
            nodes[-1]["handling"] = dict(self.handling)
        if self.gripper:
            curl = dict(enabled=True, locks=["tool.gripper"], min_ms=80, max_ms=160,
                        min_fraction=0., max_fraction=1., tolerance_fraction=0.06)
            nodes.append(dict(path="tool.gripper", role="gripper", state=dict(fraction=self.fraction),
                              actions=dict(curl=curl)))
            if self.clamp:
                nodes[-1]["state"]["gap_m"] = self.aperture()
                nodes[-1]["actions"]["clamp"] = dict(enabled=True, locks=["tool.gripper"],
                    min_ms=200, max_ms=200, min_gap_m=0.010, max_gap_m=0.090,
                    max_drift_m=0.005, settle_ms=80)
        for node in nodes:
            for op, cap in node["actions"].items():
                if op in self.defaults:
                    cap["default_ms"] = self.defaults[op]
        scene = dict(frame="world", tick_ms=TICK, tick=self.tick, remaining_ms=(HORIZON-self.tick)*TICK,
                     body_origin_m=[0., 0., 0.], body_yaw_rad=0.,
                     sites={"tool": dict(site="grip", position_m=pos)},
                     objects={k: dict(role="object" if k == "block" else "target", position_m=v.tolist())
                              for k, v in self.objects.items()})
        tree = dict(profile=CONTACT_PROFILE if self.clamp else ARM_PROFILE, robot="fetch", nodes=nodes, scene=scene)
        if self.quoted_names:
            tree["quoted_names"] = True
        return tree

    def target(self, a, start):
        if a["op"] == "move":
            return start + a["distance_m"]*np.array(DIRECTIONS[a["direction"]])
        if a["op"] == "path":
            return np.array(a["points"][-1]["position_m"])
        return self.objects[a["ref"]] if "ref" in a else np.array(a["position_m"])

    def preflight(self, program):
        preflight(self.describe(), program)

    def travel(self, end, n, *, linear=False):
        start = self.position
        for i in range(n):
            f = min(1., (i+1)/(n if linear else max(1, n-2)))
            self.step(start+f*(end-start))

    def execute(self, group):
        if "wait_ms" in group:
            self.travel(self.position, group["wait_ms"]//TICK)
            return Feedback(group["wait_ms"])
        (a,) = group["do"]
        op, start = a["op"], self.position
        if op == "path":
            samples, elapsed = [], 0
            for p in a["points"]:
                end = np.array(p["position_m"])
                self.travel(end, p["ms"]//TICK, linear=True)
                samples.append(dict(elapsed_ms=p["ms"], actual_m=self.position.tolist()))
                elapsed += p["ms"]
                if np.linalg.norm(self.position-end) > 0.030:
                    break
            return Feedback(elapsed, (samples,))
        if op == "clamp":
            samples = [self.aperture()]
            self.jaw = 1.
            for _ in range(a["ms"]//TICK):
                self.step(start)
                samples.append(self.aperture())
            return Feedback(a["ms"], (samples,))
        if op == "curl":
            self.jaw = a["fraction"]
            self.travel(start, a["ms"]//TICK)
            return Feedback(a["ms"], (self.fraction,))
        self.travel(self.target(a, start), a["ms"]//TICK, linear=a.get("mode") == "linear")
        actual = self.position-start if op == "move" else self.position
        return Feedback(a["ms"], (actual.tolist(),))
