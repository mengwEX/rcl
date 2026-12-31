"""Use the pinned, unmodified HumanoidBench Gymnasium environments."""

import contextlib
import io
import os
import sys
from pathlib import Path
from threading import RLock

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
REVISION = "cb1189039151c8aadaaa987b442da54383c87fab"
ROBOTS = ("h1hand", "h1", "g1")
TASKS = ("reach", "push", "stand")


def supported(robot, task):
    return robot in ROBOTS and task in TASKS and (robot != "g1" or task == "stand")


_stand_lock = RLock()
_stand_families = []


@contextlib.contextmanager
def _stand_defaults(robot, task):
    """HB changes two module globals on G1 construction. Contain this side effect."""
    if task != "stand":
        yield
        return
    from humanoid_bench.envs import basic_locomotion_envs as locomotion

    family = "g1" if robot == "g1" else "h1"
    with _stand_lock:
        if _stand_families and (family == "g1" or "g1" in _stand_families):
            raise RuntimeError("Isolate G1 Stand in a separate process or close the other Stand session")
        if locomotion._STAND_HEIGHT != 1.65:
            raise RuntimeError("Unexpected upstream Stand globals. Start a clean process")
        saved = locomotion._STAND_HEIGHT, locomotion._CRAWL_HEIGHT
        _stand_families.append(family)
    try:
        yield
    finally:
        with _stand_lock:
            _stand_families.remove(family)
            if family == "g1":
                # Only after env.close(): each episode uses its untouched upstream reward.
                locomotion._STAND_HEIGHT, locomotion._CRAWL_HEIGHT = saved


@contextlib.contextmanager
def create(robot, task, *, two_hands=False):
    if not supported(robot, task):
        raise ValueError(f"Unsupported robot/task pair {robot}/{task}")
    if two_hands and (robot not in ("h1hand", "h1") or task != "push"):
        raise ValueError("The two-hand policy is available for H1 and H1Hand Push")
    with _create(robot, task, two_hands=two_hands) as env:
        yield env


def maze_environment(robot):
    """Stock single-hand wrapper, with a separate planar adapter for this task."""
    if robot not in ("h1", "h1hand"):
        raise ValueError("Expected h1 or h1hand")
    return _create(robot, "maze")


def door_environment(robot):
    """Use the standard actuator space with a local standing controller."""
    if robot not in ("h1", "h1hand"):
        raise ValueError("Expected h1 or h1hand")
    return _create(robot, "door")


@contextlib.contextmanager
def _create(robot, task, *, two_hands=False):
    checkout = Path(os.environ.get("RCL_HB_PATH", ROOT / ".external/humanoid-bench")).resolve()
    if not (checkout / "humanoid_bench/env.py").is_file():
        raise FileNotFoundError("Run bash scripts/setup-sim.sh or set RCL_HB_PATH")
    if str(checkout) not in sys.path:
        sys.path.insert(0, str(checkout))
    import gymnasium as gym
    import humanoid_bench  # Registers the official tasks.
    import torch

    if Path(humanoid_bench.__file__).resolve().parent.parent != checkout:
        raise RuntimeError("Another HumanoidBench checkout was imported")
    torch.set_num_threads(1)
    args = {}
    if task not in ("stand", "door"):
        data = checkout / ("data/reach_two_hands" if two_hands else "data/reach_one_hand")
        args = dict(
            policy_type="reach_double_absolute" if two_hands else "reach_single",
            policy_path=str(data / "torch_model.pt"),
            mean_path=str(data / "mean.npy"),
            var_path=str(data / "var.npy"),
        )
    # The upstream wrapper prints joint indices during construction.
    with _stand_defaults(robot, task):
        with contextlib.redirect_stdout(io.StringIO()):
            env = gym.make(f"{robot}-{task}-v0", render_mode=None, **args)
        with contextlib.closing(env):
            if not np.isclose(env.unwrapped.dt, 0.020, rtol=0, atol=1e-12):
                raise RuntimeError("Unexpected control timestep")
            yield env


def reset(env, seed):
    # Upstream goal sampling uses legacy global NumPy RNG, while initial pose
    # noise uses Gymnasium's per-env Generator. Seed both, restoring the caller.
    previous = np.random.get_state()
    try:
        np.random.seed(seed)
        obs, _ = env.reset(seed=seed)
        return obs
    finally:
        np.random.set_state(previous)


def horizontal_frame(u):
    """Columns are the FLU basis vectors expressed in world coordinates."""
    forward = u.data.body("pelvis").xmat.reshape(3, 3)[:2, 0]
    x, y = forward / np.linalg.norm(forward)
    return np.array([[x, -y, 0.0], [y, x, 0.0], [0.0, 0.0, 1.0]])


class ReachController:
    """World setpoints -> bounded deltas accepted by HB's one-hand policy."""

    def __init__(self, u, compensate):
        self.u = u
        self.policy = u.task
        self.low = self.policy.target_low.copy()
        self.high = self.policy.target_high.copy()
        self.compensate = compensate
        self.bias = np.zeros(3)
        self.target = np.clip(u.robot.left_hand_position(), self.low, self.high)

    def command(self, target):
        self.target = target
        error = target - self.u.robot.left_hand_position()
        correction = 0
        if self.compensate:
            if np.linalg.norm(error) < 0.16:
                self.bias = np.clip(self.bias + 0.03 * error, -0.08, 0.08)
            correction = self.bias
        setpoint = np.clip(target + correction, self.low, self.high)
        delta = (setpoint - self.policy.last_target) / self.policy.max_delta
        return np.clip(delta, -1, 1).astype(np.float32)


class TwoHandController:
    """One selected hand plus a neutral target for the other. The policy owns the whole body."""

    def __init__(self, u, park_m=None):
        self.u, self.policy = u, u.task
        self.low, self.high = u.task.target_low.copy(), u.task.target_high.copy()
        self.side = "left"
        self.target = np.clip(u.robot.left_hand_position(), self.low, self.high)
        self.follow = park_m is None
        self.guard = np.array([.30, .40, 1.12] if self.follow else park_m, dtype=float)
        if (self.guard.shape != (3,) or not np.isfinite(self.guard).all() or self.guard[1] < 0 or
                np.any(self.guard < self.low) or np.any(self.guard > self.high)):
            raise ValueError("Expected a finite, reachable positive-side parking target")

    def command(self, target):
        self.target = target
        rest = self.guard.copy()
        if self.side == "left":
            rest[1] *= -1
        if self.follow:
            rest[:2] += self.u.data.body("pelvis").xpos[:2]
        desired = (target, rest) if self.side == "left" else (rest, target)
        previous = [self.policy.last_target_left, self.policy.last_target_right]
        delta = (np.clip(desired, self.low, self.high)-previous)/self.policy.max_delta
        return np.clip(delta.ravel(), -1, 1).astype(np.float32)


class StandController:
    """Standing balance, hand translation via Jacobian feedback, and finger flexion."""

    min_head_m = 1.65
    min_curl_ms = 100

    def __init__(self, u, balance):
        self.u = u
        self.balance = balance
        self.lean_m = 0.
        self.control = np.zeros(u.model.nu)
        self.control[[2, 3, 4, 7, 8, 9]] = [-0.1, 0.2, -0.1] * 2
        self.fingers = {}
        self.arms = {}
        self.targets = {}
        self.palm_guides = {}
        for side in ("left", "right"):
            ids = [u.model.actuator(f"{side}_{joint}").id for joint in
                   ("shoulder_pitch", "shoulder_roll", "shoulder_yaw", "elbow")]
            joints = u.model.actuator_trnid[ids, 0]
            self.arms[side] = (ids, u.model.jnt_dofadr[joints], u.model.jnt_qposadr[joints])
            if u.model.nu > 19:
                for finger, prefix in (("index", "FF"), ("middle", "MF"),
                                       ("ring", "RF"), ("little", "LF")):
                    path = f"{side}.hand.{finger}"
                    self.fingers[path] = [u.model.actuator(f"{side[0]}h_A_{prefix}J{j}").id
                                          for j in (3, 0)]

    def closure(self, path):
        ids = self.fingers[path]
        # Position servo lengths include the combined middle/distal tendon.
        ratios = self.u.data.actuator_length[ids] / self.u.action_high[ids]
        return float(np.clip(np.mean(ratios), 0, 1))

    def curl(self, path, fraction):
        ids = self.fingers[path]
        self.control[ids] = fraction * self.u.action_high[ids]

    def _servo(self, side, target):
        import mujoco

        u = self.u
        ids, dofs, positions = self.arms[side]
        site = u.data.site(side + "_hand")
        jac = np.zeros((3, u.model.nv))
        mujoco.mj_jacSite(u.model, u.data, jac, None, site.id)
        j = jac[:, dofs]
        # Damped least squares, with position feedback and gravity compensation.
        error = target - site.xpos
        guide = self.palm_guides.pop(side, None)
        if guide is None:
            delta = j.T @ np.linalg.solve(j @ j.T + 0.0025 * np.eye(3), error)
        else:
            # A second point rigidly attached to the palm limits rotation during finger motion.
            palm, current, goal = guide
            extra = np.empty_like(jac)
            mujoco.mj_jac(u.model, u.data, extra, None, current, palm)
            j = np.vstack((j, 0.25 * extra[:, dofs]))
            error = np.concatenate((error, 0.25 * (goal - current)))
            delta = np.linalg.solve(j.T @ j + 0.0005 * np.eye(len(dofs)), j.T @ error)
        gains = u.model.actuator_gainprm[ids, 0]
        feedforward = u.data.qfrc_bias[dofs] / gains
        self.control[ids] = (u.data.qpos[positions] + np.clip(delta * 0.6, -0.15, 0.15)
                             + feedforward - 0.014 * u.data.qvel[dofs])

    def command(self):
        u = self.u
        if self.balance:
            center = (u.data.site("left_foot").xpos[0] + u.data.site("right_foot").xpos[0]) / 2
            x = u.robot.center_of_mass_position()[0] - center - self.lean_m
            v = u.robot.center_of_mass_velocity()[0]
            self.control[[4, 9]] = u.data.qpos[[11, 16]] + 10 * x + 2.4 * v
        for side, target in self.targets.items():
            self._servo(side, target)
        return np.clip(u.task.normalize_action(self.control), -1, 1).astype(np.float32)
