"""Independent, unloaded, camera-free dual-arm dynamics. No RoboDojo evaluator."""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

from .x5 import STEP_SECONDS, SUBSTEPS, quat_wxyz


def text(values):
    return " ".join(str(float(v)) for v in values)


def mjcf(robot):
    """Translate the public X5 link frames, inertias and STL collision shapes."""
    root = ET.Element("mujoco", model="RCL dual X5")
    ET.SubElement(root, "compiler", angle="radian", balanceinertia="true")
    ET.SubElement(root, "option", timestep=str(STEP_SECONDS), gravity="0 0 0",
                  integrator="implicitfast")
    assets = ET.SubElement(root, "asset")
    links = [robot.urdf.find(f".//link[@name='{key}']")
             for key in ["base_link"]+[f"link{i}" for i in range(1, 9)]]
    for link in links:
        mesh = link.find("collision/geometry/mesh").get("filename")
        ET.SubElement(assets, "mesh", name=link.get("name"), file=str(robot.folder / mesh))
    world = ET.SubElement(root, "worldbody")
    contacts = ET.SubElement(root, "contact")
    drives = ET.SubElement(root, "actuator")
    for arm in range(2):
        prefix = ("left_", "right_")[arm]
        base = ET.SubElement(world, "body", name=prefix+"base_link", pos=text(robot.base[arm]),
                             quat=text(quat_wxyz(robot.rotation[arm])))
        objects = {"base_link": base}
        # Adjacent bodies normally have no collision. The welded base is treated as
        # world by MuJoCo, so the overlapping joint flanges need an explicit exclusion.
        ET.SubElement(contacts, "exclude", body1=prefix+"base_link", body2=prefix+"link1")
        ET.SubElement(base, "geom", type="mesh", mesh="base_link", rgba=".10 .12 .17 1")
        for j, (joint, link) in enumerate(zip(robot.joints, links[1:])):
            name = link.get("name")
            parent = objects[joint.find("parent").get("link")]
            body = ET.SubElement(parent, "body", name=prefix+name, pos=text(robot.origins[j]),
                                 quat=text(quat_wxyz(robot.offsets[j])))
            objects[name] = body
            params = link.find("inertial")
            inertia = params.find("inertia")
            tensor = " ".join(inertia.get(k) for k in ("ixx", "iyy", "izz", "ixy", "ixz", "iyz"))
            ET.SubElement(body, "inertial", pos=params.find("origin").get("xyz"),
                          mass=params.find("mass").get("value"), fullinertia=tensor)
            is_arm = j < 6
            # The source URDF limits fingers to [0, .044]. Preserve that distinction
            # from the adapter's command scale [-.010, .044].
            key = prefix+joint.get("name")
            ET.SubElement(body, "joint", name=key, type="hinge" if is_arm else "slide",
                          axis=text(robot.axes[j]), limited="true", range=text(robot.limits[j]),
                          armature=".01" if is_arm else "0")
            color = (".13 .19 .25 1" if j in (0, 3, 5, 6, 7) else
                     (".19 .56 .72 1" if arm == 0 else ".90 .52 .20 1"))
            ET.SubElement(body, "geom", type="mesh", mesh=name, rgba=color)
            kp, kd = (4400, 40) if is_arm else (2300, 100)
            ET.SubElement(drives, "general", name=key, joint=key, gainprm=str(kp), biastype="affine",
                          biasprm=f"0 {-kp} {-kd}", forcelimited="true", forcerange="-100 100")
    return root


class MuJoCo:
    def __init__(self, robot, *, scene=None):
        import mujoco
        self.mj = mujoco
        self.robot = robot
        self.model = mujoco.MjModel.from_xml_string(ET.tostring(
            mjcf(robot) if scene is None else scene, encoding="unicode"))
        self.data = mujoco.MjData(self.model)
        self.links = [self.model.body(name).id for name in ("left_link6", "right_link6")]

    def initialize(self, q):
        self.mj.mj_resetData(self.model, self.data)
        self.data.qpos[:] = np.clip(q, self.robot.limits[:, 0], self.robot.limits[:, 1]).ravel()
        self.data.ctrl[:] = q.ravel()
        self.mj.mj_forward(self.model, self.data)

    def joints(self):
        return self.data.qpos.reshape(2, -1).copy()

    def measure(self):
        return np.column_stack([self.data.xpos[self.links], self.data.xquat[self.links],
                                self.robot.openness(self.joints())])

    def advance(self, commands):
        self.data.ctrl[:] = commands.ravel()
        self.mj.mj_step(self.model, self.data, nstep=SUBSTEPS)
        self.mj.mj_forward(self.model, self.data)
        if any(w.number for w in self.data.warning):
            raise RuntimeError("MuJoCo issued a physics warning")


def start_isaac(dojo):
    from isaacsim import SimulationApp
    experience = dojo.resolve() / "third_party/IsaacLab/apps/isaaclab.python.headless.kit"
    return SimulationApp({"headless": True, "hide_ui": True, "multi_gpu": False},
                         experience=str(experience))


class Isaac:
    def __init__(self, robot, dojo: Path):
        # No import of scoring, tasks or the evaluation environment.
        sys.path.insert(0, str(dojo.resolve()))
        import isaaclab.sim as sim_utils
        import torch
        from env.robot_manager.robot_config.x5 import get_robot_config
        from isaaclab.assets import Articulation

        self.torch, self.robot = torch, robot
        self.sim = sim_utils.SimulationContext(sim_utils.SimulationCfg(
            device="cpu", dt=STEP_SECONDS, render_interval=SUBSTEPS))
        self.arms = []
        for index in range(2):
            cfg = get_robot_config()
            cfg.prim_path = f"/World/Arm{index}"
            cfg.spawn.usd_path = str(robot.folder / "ARX.usd")
            cfg.init_state.pos = tuple(robot.base[index])
            cfg.init_state.rot = tuple(quat_wxyz(robot.rotation[index]))
            self.arms.append(Articulation(cfg=cfg))
        self.sim.reset()
        for arm in self.arms:
            arm.update(STEP_SECONDS)
            if arm.joint_names != [f"joint{i}" for i in range(1, 9)]:
                raise ValueError("Unexpected USD joint order")
        self.tip = self.arms[0].find_bodies("link6")[0][0]

    def initialize(self, q):
        for arm, row in zip(self.arms, q):
            arm.reset()
            goal = self.torch.as_tensor(row, dtype=self.torch.float32).view(1, -1)
            low, high = arm.data.joint_pos_limits[0].T
            arm.write_joint_state_to_sim(goal.clamp(low, high), self.torch.zeros_like(goal))
            arm.set_joint_position_target(goal)
            arm.write_data_to_sim()
        self.sim.forward()
        for arm in self.arms:
            arm.update(STEP_SECONDS)

    def joints(self):
        return np.vstack([arm.data.joint_pos[0].numpy() for arm in self.arms]).astype(np.float64)

    def measure(self):
        pose = np.vstack([arm.data.body_link_state_w[0, self.tip, :7].numpy() for arm in self.arms])
        return np.column_stack([pose, self.robot.openness(self.joints())])

    def advance(self, commands):
        for arm, row in zip(self.arms, commands):
            goal = self.torch.as_tensor(row, dtype=self.torch.float32).view(1, -1)
            arm.set_joint_position_target(goal)
            arm.write_data_to_sim()
        for _ in range(SUBSTEPS):
            self.sim.step(render=False)
        for arm in self.arms:
            arm.update(SUBSTEPS*STEP_SECONDS)
