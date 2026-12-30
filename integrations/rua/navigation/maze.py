"""Measure body travel independently of the hand target used by the stock motion policy."""

import hashlib
import math

import numpy as np

from rcl.adapter import Feedback
from rcl.profiles import MOBILE_PROFILE
from rcl.sim import backend

from ..report import require

TICK = 20
HORIZON = 1000


def pelvis(u):
    return u.data.body("pelvis").xpos.copy()


class Recorder:
    """Only the evaluator consumes the checkpoint index, wall flags and task reward."""

    def __init__(self, env, robot, seed, frames=None):
        self.env, self.robot, self.seed = env, robot, seed
        backend.reset(env, seed)
        self.u = env.unwrapped
        require(env.spec.max_episode_steps == HORIZON and self.u.task.unwrapped.success_bar == 1200,
                "Unexpected Maze scoring or horizon")
        self.finish = self.u.data.site("intersection_d").xpos[:2].copy()
        self.hits, self.samples, self.frames = [], [], frames
        self.ticks = self.stage = self.collisions = self.held = 0
        self.total = 0.
        self.terminated = self.truncated = False
        self.lowest = float(self.u.robot.head_height())
        self.digest = hashlib.sha256()
        self.wall_ids = {i for i in range(self.u.model.ngeom)
                         if self.u.model.geom(i).name.startswith("block_collision_")}
        require(self.wall_ids, "No physical maze walls")

    def apply(self, command):
        _, reward, term, trunc, info = self.env.step(command)
        self.ticks += 1
        self.total += float(reward)
        self.terminated, self.truncated = bool(term), bool(trunc)
        pos = pelvis(self.u)
        head = float(self.u.robot.head_height())
        self.lowest = min(head, self.lowest)
        wall = bool(self.wall_ids.intersection(self.u.data.contact.geom.flatten()))
        self.collisions += int(wall)
        stage = int(info["success_subtasks"])
        if stage > self.stage:
            self.hits.append(self.ticks)
        self.stage = stage
        dist = math.dist(pos[:2], self.finish)
        self.held = self.held+1 if dist < .4 else 0
        self.digest.update(np.asarray([*command, *pos, head, stage, wall, reward], dtype="<f8").tobytes())
        if self.ticks % 50 == 0 or term or trunc:
            self.samples.append(dict(tick=self.ticks, base=pos.tolist(), wall_ticks=self.collisions, stage=stage))
        if self.frames:
            self.frames(self)
        return self.terminated or self.truncated

    def outcome(self):
        return dict(ticks=self.ticks, reached=self.stage, hits=self.hits, wall_ticks=self.collisions,
                    held_ticks=self.held, low_head_m=self.lowest, final_m=math.dist(pelvis(self.u)[:2], self.finish),
                    episode_return=self.total, passed=self.total >= 1200 if self.terminated or self.truncated else None,
                    terminated=self.terminated, truncated=self.truncated, samples=self.samples,
                    trace_sha256=self.digest.hexdigest())


class Driver:
    """Single-destination servo. No map, route, goal order, reward or success sensor in the control law."""

    def __init__(self, u, robot, labels, step, calibration, *, duration=6000):
        self.u, self.robot, self.step = u, robot, step
        self.servo = backend.ReachController(u, False)
        self.calibration, self.duration = calibration, duration
        self.previous = pelvis(u)[:2].copy()
        self.goal = self.servo.target.copy()
        self.tangent = np.array([1., 0.])
        self.tick, self.done, self.planar = 0, False, False
        require(len(set(labels)) == len(labels) == 3, "Expected three distinct waypoint names")
        positions = {name: u.data.site("intersection_"+site).xpos.copy()
                     for site, name in zip("bcd", labels)}
        self.points = dict(sorted(positions.items()))

    def describe(self):
        origin = pelvis(self.u).tolist()
        rotation = backend.horizontal_frame(self.u)
        hand = self.u.robot.left_hand_position().tolist()
        common = dict(enabled=True, locks=["body"], min_ms=400, max_ms=10000, default_ms=self.duration,
                      frame="world")
        reach = dict(common, modes=["track"], tolerance_m=0.05, low_m=self.servo.low.tolist(),
                     high_m=self.servo.high.tolist())
        body = {}
        if self.calibration is not None:
            body["go"] = dict(common, tolerance_m=0.35, low_xy_m=[-1., -1.], high_xy_m=[7., 7.])
        nodes = [dict(path="body", role="body", state=dict(position_m=origin), actions=body),
                 dict(path="left", role="side", state={}, actions={}),
                 dict(path="left.hand", role="hand", state=dict(position_m=hand), actions=dict(reach=reach))]
        sites = {"body": dict(site="pelvis", position_m=origin), "left.hand": dict(site="left_hand", position_m=hand)}
        scene = dict(frame="world", tick_ms=TICK, tick=self.tick,
                     remaining_ms=0 if self.done else (HORIZON-self.tick)*TICK,
                     body_origin_m=origin, body_yaw_rad=math.atan2(rotation[1, 0], rotation[0, 0]), sites=sites,
                     objects={k: dict(role="target", position_m=p.tolist()) for k, p in self.points.items()})
        return dict(profile=MOBILE_PROFILE, robot=self.robot+"-maze-v0", nodes=nodes, scene=scene)

    def preflight(self, program):
        """RCL checks workspace, locks and timing. This experimental adapter has no collision planner."""

    def target(self, pos, velocity):
        if not self.planar:
            return self.goal
        c = self.calibration
        delta = self.goal-pos
        ahead = delta/max(1., np.linalg.norm(delta)/c["lookahead_m"])
        normal = np.array([-self.tangent[1], self.tangent[0]])
        offset = self.u.robot.left_hand_position()[:2]-pos
        xy = (pos + ahead + c["arm_gain"]*offset + c["forward_m"]*self.tangent
              + c["lateral_m"]*normal - c["damping_s"]*velocity)
        return np.array([xy[0], xy[1], c["height_m"]])

    def execute(self, group):
        action = None
        if "do" in group:
            action, = group["do"]
            duration = action["ms"]
            self.planar = action["op"] == "go"
            if "ref" in action:
                goal = self.points[action["ref"]]
            else:
                goal = np.asarray(action["xy_m"] if self.planar else action["position_m"])
            if self.planar:
                self.goal = goal[:2].copy()
                delta = self.goal-pelvis(self.u)[:2]
                if np.linalg.norm(delta) > 1e-6:
                    self.tangent = delta/np.linalg.norm(delta)
            else:
                self.goal = goal.copy()
        else:
            duration = group["wait_ms"]
        start = self.tick
        for _ in range(duration//TICK):
            pos = pelvis(self.u)[:2]
            velocity = (pos-self.previous)/(TICK/1000)
            self.previous = pos.copy()
            self.done = self.step(self.servo.command(self.target(pos, velocity)))
            self.tick += 1
            if self.done:
                break
        measured = ()
        if action:
            actual = pelvis(self.u)[:2] if self.planar else self.u.robot.left_hand_position()
            measured = (actual.tolist(),)
        elapsed = (self.tick-start)*TICK
        return Feedback(elapsed, measured, fault="ABORTED" if elapsed != duration else None)
