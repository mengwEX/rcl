"""Torque control for the unmodified HumanoidBench G1 Stand task."""

import mujoco
import numpy as np


class G1StandController:
    """Joint PD plus gravity and estimated support forces, updated at 50 Hz.

    All array indices are resolved in actuator order. The right arm is not
    contiguous with the left arm in qpos because of the finger joints.
    """

    min_head_m = 1.20
    min_curl_ms = 2000

    def __init__(self, u, balance):
        self.u, self.balance = u, balance
        m = u.model
        self.joints = m.actuator_trnid[:, 0]
        self.q = m.jnt_qposadr[self.joints]
        self.v = m.jnt_dofadr[self.joints]
        self.rest = m.key_qpos[0, self.q].copy()
        self.weight = -m.body_subtreemass[m.body("pelvis").id] * m.opt.gravity[2]
        self.jac = np.empty((3, m.nv))
        self.kp = np.zeros(m.nu)
        self.kd = np.zeros(m.nu)
        self.targets, self.arms, self.fingers = {}, {}, {}
        self.held_rotations = {}

        def servo(name, kp, kd):
            i = m.actuator(name + "_joint").id
            self.kp[i], self.kd[i] = kp, kd
            return i

        servo("torso", 45, 1.5)
        for side in ("left", "right"):
            for name, kp, kd in (
                ("hip_pitch", 150, 6), ("hip_roll", 130, 5), ("hip_yaw", 70, 2),
                ("knee", 120, 3), ("ankle_pitch", 45, 1), ("ankle_roll", 35, 0.7),
            ):
                servo(f"{side}_{name}", kp, kd)
            ids = np.array([servo(f"{side}_{name}", kp, kd) for name, kp, kd in (
                ("shoulder_pitch", 35, 1.6), ("shoulder_roll", 35, 1.6),
                ("shoulder_yaw", 16, 0.6), ("elbow_pitch", 20, 1), ("elbow_roll", 6, 0.3),
            )])
            self.arms[side] = ids
            # Leave room for upward motion before reaching the elbow limit.
            self.rest[ids[[0, 3]]] = [-0.208, 0.32]
            for name in ("zero", "one", "two"):
                servo(f"{side}_{name}", 1, 0.05)
            for digit, names in (("index", ("three", "four")), ("middle", ("five", "six"))):
                ids = np.array([servo(f"{side}_{name}", 5, 0.05) for name in names])
                flexion = m.jnt_range[self.joints[ids], int(side == "right")].copy()
                self.fingers[f"{side}.hand.{digit}"] = (ids, flexion)
        if not self.kp.all():
            raise ValueError("Unexpected G1 actuator mapping")

    def closure(self, path):
        ids, limit = self.fingers[path]
        return float(np.clip(np.mean(self.u.data.qpos[self.q[ids]] / limit), 0, 1))

    def curl(self, path, fraction):
        ids, limit = self.fingers[path]
        self.rest[ids] = fraction * limit

    def hold_hands(self, rotation=False):
        self.held_rotations.clear()
        for side in ("left", "right"):
            site = self.u.data.site(side+"_hand")
            self.targets[side] = site.xpos.copy()
            if rotation:
                self.held_rotations[side] = site.xmat.copy().reshape(3, 3)

    def _pose_delta(self, ids, site, target, rotation):
        """Soft orientation objective for a five-joint arm during a wait."""
        angular = np.empty_like(self.jac)
        mujoco.mj_jacSite(self.u.model, self.u.data, self.jac, angular, site.id)
        # The rotational Jacobian is in world coordinates. Express the
        # shortest rotation from the observed axes to the held axes there.
        diff = rotation @ site.xmat.reshape(3, 3).T
        quat, vector = np.empty(4), np.empty(3)
        mujoco.mju_mat2Quat(quat, diff.ravel())
        mujoco.mju_quat2Vel(vector, quat, 1.)
        # An angular error of one radian has the weight of 45 mm here.
        weight = .045
        j = np.vstack((self.jac, weight*angular))[:, self.v[ids]]
        error = np.r_[target-site.xpos, weight*vector]
        return 2.8*np.linalg.solve(j.T @ j + .0005*np.eye(len(ids)), j.T @ error)

    def _servo(self, side, target):
        u = self.u
        site = u.data.site(side + "_hand")
        ids = self.arms[side]
        if side in self.held_rotations:
            delta = self._pose_delta(ids, site, target, self.held_rotations[side])
        else:
            mujoco.mj_jacSite(u.model, u.data, self.jac, None, site.id)
            j = self.jac[:, self.v[ids]]
            delta = 1.6 * (j.T @ np.linalg.solve(j @ j.T + 0.0005 * np.eye(3), target - site.xpos))
        proposed = u.data.qpos[self.q[ids]] + np.clip(delta, -0.12, 0.12)
        self.rest[ids] = np.clip(proposed, *u.model.jnt_range[self.joints[ids]].T)

    def command(self):
        u = self.u
        for side, target in self.targets.items():
            self._servo(side, target)
        force = u.data.qfrc_bias.copy()
        if self.balance:
            # Equal vertical load at both feet. Project the centre of mass
            # onto each support line to estimate the joint moments.
            x = u.robot.center_of_mass_position()[0]
            for side in ("left", "right"):
                foot = u.data.site(side + "_foot")
                point = np.array([x, foot.xpos[1], 0.0])
                mujoco.mj_jac(u.model, u.data, self.jac, None, point, u.model.site_bodyid[foot.id])
                force -= 0.5 * self.weight * self.jac[2]
        torque = (force[self.v] + self.kp * (self.rest - u.data.qpos[self.q])
                  - self.kd * u.data.qvel[self.v])
        return np.clip(u.task.normalize_action(torque), -1, 1).astype(np.float32)
