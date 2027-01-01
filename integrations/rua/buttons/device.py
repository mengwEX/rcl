"""Press physical spring-loaded switches with two X5 grippers. Local simulation only."""

import io
import xml.etree.ElementTree as ET

import numpy as np

from rcl import RCLError, dual
from rcl.adapter import Adapter, Feedback

from ...robodojo.policy.RCL.motion import state_dict
from ...robodojo.simulators import STEP_SECONDS, SUBSTEPS, MuJoCo
from ..assets import DEFAULT
from ..workcell import PALETTE, PIXELS, SIDES, CalibratedX5, home, scene
from .spec import (
    BUTTONS,
    CENTERS,
    CONTACT_MN,
    DEPTH_UM,
    DRIVES,
    KEYS,
    TICK,
    WINDOW,
    capability,
)

STROKE_Z = .998


def build(robot):
    """Model the switch travel, spring and sliding joint independently of any request."""
    root = scene(robot)
    world = root.find("worldbody")
    for part in world.findall("body"):
        if part.get("mocap"):
            world.remove(part)
    root.find("option").set("gravity", "0 0 -9.81")
    for part in world.findall(".//body"):
        part.set("gravcomp", "1")
    for ref, x in zip(KEYS, CENTERS, strict=True):
        ET.SubElement(world, "geom", name="rim_"+ref, type="cylinder", size=".045 .023",
                      pos=f"{x} -.107 .788", rgba=".07 .11 .16 1", contype="0", conaffinity="0")
        pad = ET.SubElement(world, "body", name="cap_"+ref, pos=f"{x} -.107 .838")
        ET.SubElement(pad, "joint", name=ref, type="slide", axis="0 0 -1", limited="true",
                      range="0 .015", stiffness="350", damping="5", springref="-.0014")
        ET.SubElement(pad, "geom", name=ref, type="cylinder", size=".04 .01", mass=".05",
                      rgba=".7 .7 .7 1", solref=".008 1")
    # A second camera can record the actual vertical travel for playback.
    ET.SubElement(world, "camera", name="edge", pos="0 .67 1.11", xyaxes="-1 0 0 0 -.27 1", fovy="43")
    return root


class Station:
    """The switch sensor and contact force are sampled every 4 ms. IK runs at 25 Hz."""

    def __init__(self, assets=DEFAULT, *, capture=None, drive="calibrated", register=False):
        if round(STEP_SECONDS*1000, 6) != TICK or TICK*SUBSTEPS != WINDOW:
            raise ValueError("X5 timing differs from the station clock")
        if drive not in DRIVES:
            raise ValueError("Unknown drive profile")
        self.drive = drive
        if type(register) is not bool:
            raise ValueError("Choose whether to measure switch colors at reset")
        self.register = register
        self.robot = CalibratedX5(assets, assets)
        self.sim = MuJoCo(self.robot, scene=build(self.robot))
        self.model, self.data = self.sim.model, self.sim.data
        self.frame = capture
        self.renderer = None
        self.keys = {self.model.geom(k).id: i for i, k in enumerate(KEYS)}
        self.mouths = {self.model.body(f"{side}_link{j}").id: side for side in SIDES for j in (7, 8)}
        self.force = np.zeros(6)
        if self.model.nq != 20 or self.model.nu != 16 or any(
                self.model.joint(k).qposadr[0] != 16+i for i, k in enumerate(KEYS)):
            raise ValueError("Unexpected switch joint order")

    def close(self):
        if self.renderer is not None:
            self.renderer.close()
            self.renderer = None

    def reset(self, colors=tuple(PALETTE), *, offset_mm=(0, 0)):
        if len(colors) != len(KEYS) or set(colors) != set(PALETTE):
            raise ValueError("Use one of each marker color")
        if (not isinstance(offset_mm, (list, tuple)) or len(offset_mm) != 2 or
                any(type(v) is not int or not -16 <= v <= 16 for v in offset_mm)):
            raise ValueError("Switch rail must stay within its calibrated range")
        m, d = self.model, self.data
        for i, (key, color) in enumerate(zip(KEYS, colors, strict=True)):
            y = -.107+offset_mm[i//2]/1000
            m.geom(key).rgba[:3] = PALETTE[color]
            m.body("cap_"+key).pos[1] = y
            m.geom("rim_"+key).pos[1] = y
        self.sim.mj.mj_resetData(m, d)
        q = home()
        q[:, 6:] = .003
        d.qpos[:16] = d.ctrl[:] = q.ravel()
        self.sim.mj.mj_step(m, d, nstep=50)
        self.sim.mj.mj_forward(m, d)
        self.ready = self.readings()
        self.tick = 0
        self.unexpected = False
        self.samples = [self.sample()]
        self.poses = [self.joints().ravel().tolist()]
        self.registration, self.tags = None, {}
        if self.register:
            from .registration import labels, measure

            self.registration = measure(self.rgb())
            self.tags = labels(self.registration)
        return Adapter(self)

    def joints(self):
        return self.data.qpos[:16].reshape(2, 8)

    def readings(self):
        q, d = self.joints(), self.data
        return np.column_stack([d.xpos[self.sim.links], d.xquat[self.sim.links], self.robot.openness(q)])

    def sample(self):
        """Micrometres of downward displacement and millinewtons of normal fingertip load."""
        depth = np.rint(self.data.qpos[16:]*1e6).astype(int).tolist()
        loads = [0.0]*len(KEYS)
        for idx, contact in enumerate(self.data.contact):
            g, h = contact.geom
            if h in self.keys:
                g, h = h, g
            side = self.mouths.get(self.model.geom_bodyid[h])
            if g not in self.keys or side is None or KEYS[self.keys[g]] not in BUTTONS[side]:
                self.unexpected = True
                continue
            self.sim.mj.mj_contactForce(self.model, self.data, idx, self.force)
            loads[self.keys[g]] += max(0., self.force[0])
        return [*depth, *(round(v*1000) for v in loads)]

    def position(self, key):
        center = self.data.geom(key).xpos
        return [float(center[0]), float(center[1]), float(center[2]+.01)]

    def describe(self):
        tree = dual.describe(state_dict(self.readings()), robot="x5_buttons", tick_ms=TICK, tick=self.tick,
                             low_m=[-.5, -.4, .9], high_m=[.5, .15, 1.1],
                             tolerance_m=.015, tolerance_rad=.1, tolerance_fraction=.08)
        for node in tree["nodes"]:
            node["actions"].clear()
            if node["role"] != "tool":
                continue
            side = node["path"].split(".")[0]
            node["actions"]["press"] = capability(side)
            node["state"]["switches"] = {k: self.samples[-1][KEYS.index(k)] >= DEPTH_UM for k in BUTTONS[side]}
        tree["scene"]["objects"] = {k: {"role": "target", "position_m": self.position(k)} for k in KEYS}
        for k, tag in self.tags.items():
            tree["scene"]["objects"][k]["tags"] = [tag]
        return tree

    def preflight(self, program):
        if self.unexpected or any(v >= DEPTH_UM for v in self.samples[-1][:4]):
            raise RCLError("PRECONDITION", "Inspect the station before another press")
        for group in program["steps"]:
            for item in group.get("do", []):
                side = item["target"].split(".")[0]
                if item["op"] != "press" or item["ref"] not in BUTTONS[side]:
                    raise RCLError("UNSUPPORTED", "Expected a registered switch and its assigned tool")

    def targets(self, group):
        """Use one shared profile, with independent horizontal setpoints for each tool."""
        if "wait_ms" in group:
            yield self.readings(), group["wait_ms"]//TICK
            return
        air = self.ready.copy()
        low = air.copy()
        for action in group["do"]:
            side = SIDES.index(action["target"].split(".")[0])
            key = action["ref"]
            air[side, :2] = low[side, :2] = self.position(key)[:2]
            low[side, 2] = STROKE_Z
        previous = self.readings()
        # With a ramp the threshold crossings on approach and release add a
        # measured 40 ms to the plateau. Spend this window settling at rest.
        correction = WINDOW if self.drive == "calibrated" else 0
        hold = group["do"][0]["hold_ms"]-correction
        for target, ms in ((air, 800), (low, 400), (low, hold), (air, 400), (self.ready, 800),
                           (self.ready, correction)):
            for t in range(WINDOW, ms+1, WINDOW):
                yield previous+(target-previous)*(t/ms), SUBSTEPS
            previous = target

    def execute(self, group):
        start = self.tick
        for pose, ticks in self.targets(group):
            for cycle in range(0, ticks, SUBSTEPS):
                previous = self.data.ctrl.copy()
                target = self.robot.controls(self.joints(), pose).ravel()
                count = min(SUBSTEPS, ticks-cycle)
                for i in range(1, count+1):
                    self.data.ctrl[:] = target if self.drive == "step" else previous+(target-previous)*(i/count)
                    self.sim.mj.mj_step(self.model, self.data)
                    self.sim.mj.mj_forward(self.model, self.data)
                    self.tick += 1
                    self.samples.append(self.sample())
                self.poses.append(self.joints().ravel().tolist())
                if self.frame:
                    self.frame(self)
        if any(w.number for w in self.data.warning):
            raise ValueError("Physics warning during press")
        values = []
        selected = set()
        rows = self.samples[start:]
        for action in group.get("do", []):
            i = KEYS.index(action["ref"])
            selected.add(i)
            values.append({"active_samples": [row[i] >= DEPTH_UM for row in rows],
                           "contact_samples": [row[i+4] >= CONTACT_MN for row in rows]})
        if any(row[i] >= DEPTH_UM or row[i+4] >= CONTACT_MN for i in set(range(4))-selected for row in rows):
            self.unexpected = True
        return Feedback((self.tick-start)*TICK, tuple(values), "ABORTED" if self.unexpected else None)

    def rgb(self, camera="head"):
        from PIL import Image
        if self.renderer is None:
            self.renderer = self.sim.mj.Renderer(self.model, width=PIXELS[0], height=PIXELS[1])
        self.renderer.update_scene(self.data, camera=camera)
        stream = io.BytesIO()
        Image.fromarray(self.renderer.render()).save(stream, format="PNG")
        return stream.getvalue()
