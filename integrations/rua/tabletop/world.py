"""Independent Fetch-derived two-object device. No registered Gymnasium scores here."""

import mujoco as mj
import numpy as np
from gymnasium_robotics.utils import mujoco_utils

from ..contact.fetch import Driver as FetchDriver
from ..contact.fetch import environment
from .tasks import CUBES, HORIZON, TICK, layout, targets
from .trials import PROFILE as PROFILE

RGBA = {"red": [0.96, 0.02, 0.045, 1], "blue": [0.015, 0.14, 0.98, 1], "white": [0.98]*3+[1.]}


class World:
    """Compile an in-memory copy of the installed Fetch scene plus one free box."""

    def __init__(self):
        with environment("pick") as env:
            u = env.unwrapped
            source = mj.MjSpec.from_file(u.fullpath)
            self.initial = (u.initial_qpos.copy(), u.initial_qvel.copy(), u.initial_time)
            self.substeps = u.n_substeps
        source.site("target0").rgba = [0]*4
        source.site("object0").rgba = [0]*4
        source.geom("object0").material = ""
        box = source.worldbody.add_body(name="object1", pos=[1.3, 0.75, 0.425])
        box.add_joint(name="object1:joint", type=mj.mjtJoint.mjJNT_FREE, damping=0.01)
        box.add_geom(name="object1", type=mj.mjtGeom.mjGEOM_BOX, size=[0.025]*3, mass=2, condim=3)
        # Non-colliding decals. No force fields, welds to objects, or changes to material mechanics.
        for k in ("p", "q", "base", "spare"):
            source.worldbody.add_site(name=k, type=mj.mjtGeom.mjGEOM_CYLINDER,
                                      pos=[1.3, 0.75, 0.4003], size=[0.045, 0.0002, 0.0002])
        self.model = m = source.compile()
        self.data = mj.MjData(m)
        mujoco_utils.reset_mocap_welds(m, self.data)
        if abs(m.opt.timestep*self.substeps*1000-TICK) > 1e-9:
            raise ValueError("Unexpected Fetch clock")
        self.names = dict(a="object0", b="object1")
        self.cubes = {k: m.geom(v).id for k, v in self.names.items()}
        self.table = int(m.body("table0").geomadr[0])
        self.fingers = [m.geom(f"robot0:{side}_gripper_finger_link").id for side in ("l", "r")]

    def reset(self, task, seed):
        m, d = self.model, self.data
        self.task, self.spec = task, layout(task, seed)
        q, v, time = self.initial
        mj.mj_resetData(m, d)
        d.qpos[:len(q)] = q
        d.qvel[:len(v)] = v
        d.time = time
        for k, name in self.names.items():
            d.joint(name+":joint").qpos[:] = [*self.spec["initial"][k], 1, 0, 0, 0]
            d.joint(name+":joint").qvel[:] = 0
            m.geom(name).rgba[:] = RGBA[self.spec["palette"][k]]
        for k in ("p", "q", "base", "spare"):
            site = m.site(k)
            if k in self.spec["targets"]:
                site.pos[:] = [*self.spec["targets"][k][:2], 0.4003]
                site.rgba[:] = RGBA[self.spec["palette"].get(k, "white")]
            else:
                site.pos[:] = 0
                site.rgba[:] = 0
        mj.mj_forward(m, d)
        return self.read()

    def read(self):
        d = self.data
        cubes = {k: d.body(name).xpos.tolist() for k, name in self.names.items()}
        fingers = [float(d.joint(f"robot0:{side}_gripper_finger_joint").qpos[0]) for side in ("l", "r")]
        return dict(hand=d.site("robot0:grip").xpos.tolist(), objects=cubes,
                    points=targets(self.task, self.spec, cubes), gap=sum(fingers))

    def advance(self, action):
        if action.shape != (4,) or not np.isfinite(action).all() or abs(action).max() > 1:
            raise ValueError("Invalid control")
        # Same per-step control mapping as FetchPickAndPlace. Physics runs at 500 Hz.
        ctrl = np.concatenate([action[:3]*0.05, [1., 0., 1., 0.], np.repeat(action[3], 2)])
        mujoco_utils.ctrl_set_action(self.model, self.data, ctrl)
        mujoco_utils.mocap_set_action(self.model, self.data, ctrl)
        mj.mj_step(self.model, self.data, nstep=self.substeps)
        return self.read()

    def instrumentation(self):
        pairs = {tuple(sorted(pair)) for pair in self.data.contact.geom}
        def touching(i, j):
            return tuple(sorted((i, j))) in pairs
        speed = {k: float(np.linalg.norm(self.data.joint(name+":joint").qvel[:3]))
                 for k, name in self.names.items()}
        return dict(touch={k: [touching(i, f) for f in self.fingers] for k, i in self.cubes.items()},
                    table={k: touching(i, self.table) for k, i in self.cubes.items()},
                    stack=touching(*self.cubes.values()), speed=speed)


class Recorder:
    """Keep contacts, velocities and scoring outside both the driver and operator."""

    def __init__(self, world, task, seed, frames=None):
        self.world, self.frames = world, frames
        self.start = world.reset(task, seed)
        self.log = []

    def step(self, action):
        if len(self.log) >= HORIZON:
            raise ValueError("Out of time")
        obs = self.world.advance(action)
        row = dict(action=action.tolist(), hand=obs["hand"], gap=obs["gap"], objects=obs["objects"],
                   **self.world.instrumentation())
        self.log.append(row)
        if self.frames:
            self.frames(self.world, row)
        return obs

    def finish(self, driver):
        used = driver.tick
        while driver.tick < HORIZON:
            driver.step(driver.position.copy())
        return dict(start=self.start, used=used, ticks=self.log)


class Driver(FetchDriver):
    def __init__(self, *args, registration=None, **kwargs):
        self.registration = registration
        super().__init__(*args, **kwargs)

    def update(self, obs):
        self.position = np.array(obs["hand"])
        self.objects = {k: np.array(p) for k, p in (obs["objects"] | obs["points"]).items()}
        self.gap = obs["gap"]
        self.fraction = float(np.clip(1-self.gap/0.100, 0., 1.))

    def describe(self):
        tree = super().describe()
        tree["robot"] = "tabletop"
        scene = tree["scene"]
        scene["remaining_ms"] = (HORIZON-self.tick)*TICK
        for k in CUBES:
            scene["objects"][k]["role"] = "object"
        if self.registration is not None:
            from .registration import annotate, labels
            annotate(scene["objects"], labels(self.registration))
        return tree
