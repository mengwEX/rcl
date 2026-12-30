"""Independent visual inspection fixture with measured joint feedback. Simulation only."""

import math
import xml.etree.ElementTree as ET
from copy import deepcopy

import numpy as np

from rcl import dual
from rcl.adapter import Feedback
from rcl.language import DIRECTIONS, RCLError
from rcl.pose import interpolate

from ..robodojo.policy.RCL.motion import as_rows, state_dict
from ..robodojo.simulators import MuJoCo, mjcf
from ..robodojo.x5 import X5

TICK = 40
SIDES = ("left", "right")
POSE_EPS, CURL_EPS = 0.015, 0.08
HEIGHT = 1.035
FLOOR = 0.765
WIDTH, PIXELS = 1.12, (640, 400)
EYE = [0, -0.17, 1.95]
PALETTE = {"red": [0.91, 0.035, 0.055], "blue": [0.015, 0.26, 0.97],
           "green": [0.025, 0.73, 0.23], "yellow": [0.98, 0.76, 0.015]}


def home():
    # Point the grippers down, at half physical travel, away from the markers.
    return np.array([[0, 1.5, 1.3, 0.2-math.pi/2, 0, 0, 0.022, 0.022]] * 2)


class CalibratedX5(X5):
    """Map the two physical endpoints to 0% and 100%, without overdrive."""

    def __init__(self, raw, dojo):
        super().__init__(raw, dojo)
        if not np.array_equal(self.limits[6], self.limits[7]):
            raise ValueError("This example requires symmetric jaws")
        self.aperture = self.limits[6].copy()


def scene(robot):
    root = mjcf(robot)
    world = root.find("worldbody")
    visual = ET.SubElement(root, "visual")
    ET.SubElement(visual, "global", offwidth="1280", offheight="800")
    ET.SubElement(visual, "headlight", ambient="0.50 0.50 0.50", diffuse="0.45 0.45 0.45",
                  specular="0.15 0.15 0.15")
    # This tabletop is visual only. Inspect sites are 270 mm above the surface.
    ET.SubElement(world, "geom", type="plane", size="2 2 .1", pos=f"0 0 {FLOOR}",
                  rgba=".8 .83 .87 1", contype="0", conaffinity="0")
    for name in "abcd":
        ET.SubElement(world, "body", name="pad_"+name, mocap="true", pos="0 0 0")
        pad = world[-1]
        ET.SubElement(pad, "geom", name="rim_"+name, type="cylinder", size=".051 .002",
                      rgba=".10 .15 .21 1", contype="0", conaffinity="0")
        ET.SubElement(pad, "geom", name="fill_"+name, type="cylinder", pos="0 0 .002",
                      size=".046 .002", contype="0", conaffinity="0")
    # Keep the tool colors neutral so the hue of a marker is unambiguous.
    for g in root.findall(".//geom[@mesh]"):
        if g.get("mesh") in ("link2", "link3", "link5"):
            g.set("rgba", ".55 .59 .65 1")
    angle = math.degrees(2*math.atan((PIXELS[1]/PIXELS[0])*WIDTH/(2*(EYE[2]-FLOOR-.005))))
    ET.SubElement(world, "camera", name="head", pos=" ".join(map(str, EYE)), fovy=str(angle))
    return root


class Bench:
    """Overhead RGB with registered, opaque marker IDs. No scored target in the tree."""

    def __init__(self, raw, dojo, *, point_only=False):
        self.robot = CalibratedX5(raw, dojo)
        self.point_only = point_only
        self.rig = MuJoCo(self.robot, scene=scene(self.robot))
        self.renderer = None

    def place(self, points, colors):
        rig = self.rig
        for name, xyz in points.items():
            body = rig.model.body("pad_"+name)
            rig.data.mocap_pos[body.mocapid[0]] = [*xyz[:2], FLOOR+.001]
            rig.model.geom("fill_"+name).rgba[:3] = PALETTE[colors[name]]
        rig.mj.mj_forward(rig.model, rig.data)
        self.driver.set_points(points)

    def reset(self, points, colors):
        self.rig.initialize(home())
        self.driver = (Driver(self.rig, self.robot, point_weight=0.005, settle_ticks=2)
                       if self.point_only else Driver(self.rig, self.robot))
        self.place(points, colors)
        return self.driver

    def rgb(self):
        from PIL import Image, ImageDraw, ImageFont
        if self.renderer is None:
            self.renderer = self.rig.mj.Renderer(self.rig.model, width=PIXELS[0], height=PIXELS[1])
        self.renderer.update_scene(self.rig.data, camera="head")
        image = Image.fromarray(self.renderer.render())
        pen = ImageDraw.Draw(image)
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 27)
        scale = PIXELS[0]/WIDTH
        for name, point in self.driver.points.items():
            u = round(PIXELS[0]/2 + (point[0]-EYE[0])*scale)
            v = round(PIXELS[1]/2 - (point[1]-EYE[1])*scale)
            # Label the fiducial beside the color disc, even if a moving arm occludes it.
            pen.rounded_rectangle((u-16, v-70, u+16, v-36), radius=8, fill="#182433")
            pen.text((u, v-54), name, fill="white", font=font, anchor="mm")
        return image

    def close(self):
        if self.renderer is not None:
            self.renderer.close()
            self.renderer = None


class Driver:
    """Feedback driver. The compiler checks every group, then we check local geometry."""

    def __init__(self, rig, robot, *, point_weight=0.12, settle_ticks=0):
        self.rig = rig
        self.robot = robot
        self.point_weight = point_weight
        if type(settle_ticks) is not int or settle_ticks < 0:
            raise ValueError("Invalid settling budget")
        self.settle_ticks = settle_ticks
        self.tick = 0
        self.points = {}
        self.trace = [self.rig.joints().tolist()]

    def set_points(self, points):
        self.points = deepcopy(points)

    def state(self):
        return state_dict(self.rig.measure())

    def describe(self):
        tree = dual.describe(self.state(), robot="x5_inspection", tick_ms=TICK, tick=self.tick,
                             low_m=[-0.48, -0.28, 0.98], high_m=[0.48, 0.10, 1.10],
                             tolerance_m=POSE_EPS, tolerance_rad=0.1, tolerance_fraction=CURL_EPS)
        for name, point in self.points.items():
            tree["scene"]["objects"][name] = dict(position_m=list(point), role="target")
        for node in tree["nodes"]:
            caps = node["actions"]
            base = dict(enabled=True, min_ms=400, max_ms=2400, locks=[node["path"]])
            if node["role"] == "tool":
                pose = caps.pop("pose")
                i = SIDES.index(node["path"].split(".")[0])
                x = float(self.robot.base[i, 0])
                caps["reach"] = dict(base, frame="world", modes=["track", "linear"],
                                     low_m=[x-0.18, *pose["low_m"][1:]],
                                     high_m=[x+0.18, *pose["high_m"][1:]], tolerance_m=POSE_EPS)
                caps["move"] = dict(base, directions=list(DIRECTIONS), max_m=0.15,
                                    frame="body", tolerance_m=POSE_EPS)
            if node["role"] == "gripper":
                caps["curl"].update(base)
        return tree

    def _resolve(self, state, group):
        """Prefer the starting orientation and keep each arm in its independent half-space."""
        resolved = deepcopy(group)
        for a in resolved.get("do", []):
            if a["op"] == "curl":
                continue
            side = a["target"].split(".")[0]
            start = state[side]
            if a["op"] == "reach":
                target = self.points[a["ref"]] if "ref" in a else a["position_m"]
            elif a["op"] == "move":
                delta = np.array(DIRECTIONS[a["direction"]])*a["distance_m"]
                target = (start["position_m"] + delta).tolist()
            else:
                raise RCLError("UNSUPPORTED", "Expected reach, move or curl")
            x = self.robot.base[SIDES.index(side), 0]
            if not (abs(target[0]-x) <= 0.18 and -0.28 <= target[1] <= 0.10 and 0.98 <= target[2] <= 1.10):
                raise RCLError("LIMIT", "Tool would leave its inspection volume", target=a["target"])
            if math.dist(start["position_m"], target) > 0.60 * a["ms"]/1000:
                raise RCLError("LIMIT", "Reduce travel or allow more time", target=a["target"])
            a.update(op="pose", position_m=list(target), orientation_xyzw=start["orientation_xyzw"])
        return resolved

    def preflight(self, program):
        state = self.state()
        for group in program["steps"]:
            for action in self._resolve(state, group).get("do", []):
                side = action["target"].split(".")[0]
                if action["op"] == "pose":
                    state[side]["position_m"] = action["position_m"]

    def references(self, start, resolved):
        """For track only, reserve time inside the existing deadline to settle."""
        active = {}
        if self.settle_ticks:
            for a in resolved.get("do", []):
                if a.get("mode") != "track":
                    continue
                side = a["target"].split(".")[0]
                distance = math.dist(start[side]["position_m"], a["position_m"])
                minimum = math.ceil(distance / (0.60*TICK/1000))
                ticks = max(1, minimum, a["ms"]//TICK-self.settle_ticks)
                active[side] = (a, ticks)
        for i, goal in enumerate(dual.sample_group(start, resolved, TICK), 1):
            for side, (action, travel) in active.items():
                goal[side].update(interpolate(start[side], action, min(1, i/travel)))
            yield goal

    def execute(self, group):
        start = self.state()
        resolved = self._resolve(start, group)
        # Only point-only requests may use a different orientation preference.
        # All holds, relative moves and gripper-only groups keep their old weights.
        weights = [0.12, 0.12]
        for a in group.get("do", []):
            if a["op"] == "reach":
                weights[SIDES.index(a["target"].split(".")[0])] = self.point_weight
        ticks = 0
        for goal in self.references(start, resolved):
            command = self.robot.controls(self.rig.joints(), np.asarray(as_rows(goal)), weights=weights)
            self.rig.advance(command)
            self.trace.append(self.rig.joints().tolist())
            self.tick += 1
            ticks += 1
        measured = self.state()
        values = []
        for a in group.get("do", []):
            side = a["target"].split(".")[0]
            if a["op"] == "curl":
                value = measured[side]["fraction"]
            elif a["op"] == "move":
                value = np.subtract(measured[side]["position_m"], start[side]["position_m"]).tolist()
            else:
                value = measured[side]["position_m"]
            values.append(value)
        return Feedback(ticks*TICK, tuple(values))
