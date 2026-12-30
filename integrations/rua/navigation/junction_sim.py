"""Physical recorder and sign reader for the three-way fork."""

import hashlib
import io
import math
from collections import deque

import numpy as np
from PIL import Image

from rcl.sim import backend

from ..contact.inference import rgb_digest
from ..report import require
from . import junction as scene
from .maze import Driver, pelvis


class Recorder:
    def __init__(self, env, seed, frames=None):
        backend.reset(env, seed)
        self.env, self.u, self.frames = env, env.unwrapped, frames
        self.terminated = self.truncated = False
        self.samples, self.last = [], deque(maxlen=50)
        self.ticks = self.walls = 0
        self.digest = hashlib.sha256()
        self.lowest = float(self.u.robot.head_height())
        self.wall_ids = {i for i in range(self.u.model.ngeom)
                         if self.u.model.geom(i).name.startswith("block_collision_")}
        require(self.wall_ids and env.spec.max_episode_steps == scene.END, "Unexpected environment")

    def apply(self, command):
        _, _, term, trunc, _ = self.env.step(command)
        self.terminated, self.truncated = bool(term), bool(trunc)
        self.ticks += 1
        pos = pelvis(self.u)
        h = float(self.u.robot.head_height())
        self.lowest = min(self.lowest, h)
        wall = bool(self.wall_ids.intersection(self.u.data.contact.geom.flatten()))
        self.walls += int(wall)
        self.digest.update(np.asarray([*command, *pos, h, wall], dtype="<f8").tobytes())
        self.last.append(pos[:2].tolist())
        if self.ticks % 50 == 0 or term or trunc:
            self.samples.append(dict(tick=self.ticks, xy=self.last[-1], walls=self.walls))
        if self.frames:
            self.frames(self)
        return self.terminated or self.truncated

    def outcome(self):
        return dict(ticks=self.ticks, wall_ticks=self.walls, low_head_m=self.lowest, samples=self.samples,
                    last=list(self.last), trace_sha256=self.digest.hexdigest(), terminated=self.terminated,
                    truncated=self.truncated)


def sample(png, projections):
    with Image.open(io.BytesIO(png)) as image:
        def ring(x, y, radius):
            return [list(image.getpixel((round(x+.75*radius*math.cos(i*math.pi/4)),
                                         round(y+.75*radius*math.sin(i*math.pi/4))))) for i in range(8)]
        return {key: ring(*point) for key, point in sorted(projections.items())}


class Signs:
    """Camera registrations happen at observable snapshots. No task order is passed to the driver."""

    def __init__(self, camera, paint, *, color=True, replay=None):
        self.camera, self.paint, self.color = camera, paint, color
        self.replay, self.log = replay, {}
        self.png = None

    def __call__(self, tick, points):
        key = str(tick)
        if key not in self.log:
            if self.camera:
                projections = {}
                self.png = self.camera(points, self.paint(tick), color=self.color, projections=projections)
                row = dict(rgb=rgb_digest(self.png), samples=sample(self.png, projections))
            else:
                row = self.replay[key]
            self.log[key] = row
        return scene.observed(self.log[key]["samples"])


class Junction(Driver):
    """The same travel controller plus an optional calibrated XY setpoint correction."""

    def __init__(self, record, robot, labels, params, offset, vision=None, publish=True):
        super().__init__(record.u, robot, labels[:3], record.apply, params)
        self.points = dict(sorted((name, np.array([x, y, 1.])) for name, (x, y) in zip(labels, scene.POINTS)))
        self.offset = np.array([*offset, 0.])
        self.vision, self.publish = vision, publish

    def target(self, pos, velocity):
        target = super().target(pos, velocity)
        if not self.planar:
            return target
        if self.calibration.get("negative_x_gain"):
            gain = self.calibration.get("arrival_m", 0.)
            if gain and self.tangent[0] > 0.:
                scale = min(1., max(0., 1.5-math.dist(pos, self.goal)))
                target[1] += gain*self.tangent[0]*scale
            return target+self.offset*max(0., -self.tangent[0])
        return target+self.offset

    def describe(self):
        tree = super().describe()
        tree["robot"] = self.robot+"-junction"
        if self.vision is not None:
            tags = self.vision(self.tick, self.points)
            if self.publish:
                for key, values in tags.items():
                    tree["scene"]["objects"][key]["tags"] = values
        return tree
