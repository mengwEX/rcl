"""World-space FK and local IK for the empty dual-X5 actuator experiment."""

import math
import xml.etree.ElementTree as ET

import numpy as np
import yaml
from scipy.spatial.transform import Rotation

from .policy.RCL.features import SIDES


def vector(triple):
    x = np.asarray([float(v) for v in triple.split()])
    if x.shape != (3,):
        raise ValueError("Expected a URDF triple")
    return x


def quat_wxyz(matrix):
    return Rotation.from_matrix(matrix).as_quat()[[3, 0, 1, 2]]


def matrix_wxyz(q):
    return Rotation.from_quat(np.asarray(q)[[1, 2, 3, 0]]).as_matrix()


class X5:
    def __init__(self, raw, dojo):
        self.folder = (raw / "Assets/Robots/x5").resolve()
        self.urdf = ET.parse(self.folder / "X5A.urdf")
        self.joints = [self.urdf.find(f".//joint[@name='joint{i}']") for i in range(1, 9)]
        self.limits = np.asarray([[float(j.find("limit").get(k)) for k in ("lower", "upper")]
                                  for j in self.joints])
        tip = yaml.safe_load((self.folder / "robot_config.yml").read_text())
        self.aperture = tip["gripper_scale"]
        self.origins = [vector(j.find("origin").get("xyz")) for j in self.joints]
        self.offsets = Rotation.from_euler("xyz", [vector(j.find("origin").get("rpy"))
                                                   for j in self.joints]).as_matrix()
        self.axes = np.array([vector(j.find("axis").get("xyz")) for j in self.joints])
        configs = yaml.safe_load((dojo / "env_cfg/robot/dual_x5.yml").read_text())["robots"]
        self.base = np.asarray([cfg["default_root_pos"] for cfg in configs])
        self.rotation = np.asarray([matrix_wxyz(cfg["default_root_rot"]) for cfg in configs])
        if len(configs) != len(SIDES) or tip["ee_link"] != "link6":
            raise ValueError("Expected the two reference X5 link6 frames")

    def initial(self, packed):
        """Expand normalized gripper commands to the two sliding finger joints."""
        lo, hi = self.aperture
        gap = np.clip(lo+(hi-lo)*packed[:, -1:], lo, hi)
        return np.column_stack([packed[:, :-1], gap, gap])

    def openness(self, q):
        lo, hi = self.aperture
        return np.clip((q[:, 6:].mean(axis=1)-lo)/(hi-lo), 0, 1)

    def fk(self, arm, q):
        p = self.base[arm]
        rot = self.rotation[arm]
        origins, axes = [], []
        spins = Rotation.from_rotvec(self.axes[:6] * q[:6, None]).as_matrix()
        for i in range(6):
            p = p + rot @ self.origins[i]
            rot = rot @ self.offsets[i]
            origins.append(p)
            axes.append(rot @ self.axes[i])
            rot = rot @ spins[i]
        axes = np.asarray(axes)
        linear = np.cross(axes, p-origins)
        return p, rot, np.vstack([linear.T, axes.T])

    def solve(self, arm, q, goal, *, rotation_weight=0.12):
        """Damped least squares, warm-started at the measured joint positions."""
        origin = q[:6].copy()
        j = origin.copy()
        target = matrix_wxyz(goal[3:7])
        for _ in range(12):
            position, rotation, jac = self.fk(arm, j)
            angle = Rotation.from_matrix(target @ rotation.T).as_rotvec()
            residual = np.r_[goal[:3]-position, angle]
            if np.linalg.norm(residual[:3]) < 2e-5 and np.linalg.norm(angle) < 2e-4:
                break
            jac[3:] *= rotation_weight
            residual[3:] *= rotation_weight
            inc = np.linalg.solve(jac.T @ jac + 1e-5*np.eye(6), jac.T @ residual)
            j += inc / max(1, np.max(abs(inc))/0.15)
            j = np.clip(j, self.limits[:6, 0], self.limits[:6, 1])
        # The stock arm declares 5 rad/s. Limit requested motion over one 40 ms interval.
        return origin + np.clip(j-origin, -0.20, 0.20)

    def controls(self, q, goal, *, weights=None):
        commands = self.initial(np.column_stack([q[:, :6], goal[:, 7]]))
        for i in range(len(SIDES)):
            commands[i, :6] = self.solve(i, q[i], goal[i], rotation_weight=0.12 if weights is None else weights[i])
        return commands

    def forward(self, q):
        rows = []
        for i, open_fraction in enumerate(self.openness(q)):
            p, r, _ = self.fk(i, q[i])
            rows.append([*p, *quat_wxyz(r), open_fraction])
        return np.array(rows)


STEP_SECONDS = 0.004
SUBSTEPS = 10
if not math.isclose(STEP_SECONDS * SUBSTEPS, 0.04):
    raise ValueError("Unexpected control period")
