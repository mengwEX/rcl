"""One small, flat-ground step in HumanoidBench G1 Stand. Simulation only."""

import mujoco
import numpy as np

from .backend import horizontal_frame


def _blend(t, duration):
    """Position, velocity and acceleration for a rest-to-rest displacement."""
    if t <= 0:
        return np.zeros(3)
    if t >= duration:
        return np.array([1., 0., 0.])
    x = t/duration
    return np.array([x**3*(10-15*x+6*x*x), 30*x*x*(1-x)**2/duration,
                     60*x*(1-x)*(1-2*x)/duration**2])


def _hold(position):
    reference = np.zeros((3, 3))
    reference[0] = position
    return reference


def _rotation_error(matrix):
    quat = np.empty(4)
    error = np.empty(3)
    mujoco.mju_mat2Quat(quat, matrix.ravel())
    mujoco.mju_quat2Vel(error, quat, 1.)
    return error


class Stride:
    """A five-second torque trajectory with feedback every 20 ms.

    Track the mass centre, pelvis orientation and both six-dimensional foot
    frames. Each reference starts at the current measured configuration.
    After five seconds the same feedback holds the resulting stance.
    """

    def __init__(self, controller, moving, displacement):
        self.controller = controller
        u = controller.u
        m, d = u.model, u.data
        self.pelvis = m.body("pelvis").id
        self.feet = np.array([m.site(side + "_foot").id for side in ("left", "right")])
        self.ankles = m.site_bodyid[self.feet]
        self.moving, self.delta = moving, displacement
        self.start = d.site_xpos[self.feet].copy()
        self.centre = d.subtree_com[self.pelvis].copy()
        self.basis = horizontal_frame(u)
        self.rotations = []
        for joint in self.ankles:
            forward = d.xmat[joint].reshape(3, 3)[:2, 0]
            x, y = forward / np.linalg.norm(forward)
            self.rotations.append(np.array([[x, -y, 0.], [y, x, 0.], [0., 0., 1.]]))
        self.mass = np.empty((m.nv, m.nv))
        self.previous = None
        self.peak_command = 0.
        self.min_margin = float("inf")

    def _references(self, t):
        transfer = _blend(t-.18, 1.66)
        centre = _blend(t-2.98, 1.64)
        swing = _blend(t-2.1, .62)
        lift = .031*(_blend(t-1.84, .48)-_blend(t-2.50, .48))
        bend = .041*(_blend(t, .70)-_blend(t-4.18, .67))

        # Shift just inside the supporting foot. Keeping the mass centre
        # right above the ankle can exhaust the ankle roll joint range.
        offset = self.start[1-self.moving] - self.start.mean(axis=0)
        offset[1] *= .945
        offset[0] -= .008
        com = _hold(self.centre) + np.outer(transfer-centre, offset) + np.outer(centre, self.delta/2)
        com[:, 2] -= bend
        feet = [_hold(p) for p in self.start]
        feet[self.moving] += np.outer(swing, self.delta)
        feet[self.moving][:, 2] += lift
        return com, feet

    def _accelerations(self, t):
        controller = self.controller
        u = controller.u
        m, d = u.model, u.data
        com, feet = self._references(t)
        jac = np.zeros((18, m.nv))
        goal = np.empty(18)
        mujoco.mj_jacSubtreeCom(m, d, jac[:3], self.pelvis)
        gain = np.array([68., 58., 140.])
        goal[:3] = com[2] + gain*(com[0]-d.subtree_com[self.pelvis]) + 2*np.sqrt(gain)*(com[1]-jac[:3]@d.qvel)
        # MuJoCo expresses free-joint angular velocity in local coordinates.
        jac[3:6, 3:6] = np.eye(3)
        rotation = d.xmat[self.pelvis].reshape(3, 3)
        goal[3:6] = 250*_rotation_error(rotation.T@self.basis) - 30*d.qvel[3:6]
        for i, site in enumerate(self.feet):
            offset = 6+6*i
            block = jac[offset:offset+6]
            mujoco.mj_jacSite(m, d, block[:3], block[3:], site)
            p, v, a = feet[i]
            velocity = block@d.qvel
            goal[offset:offset+3] = a + 400*(p-d.site_xpos[site]) + 34*(v-velocity[:3])
            measured = d.xmat[self.ankles[i]].reshape(3, 3)
            goal[offset+3:offset+6] = 250*_rotation_error(self.rotations[i]@measured.T) - 26*velocity[3:]
        if self.previous is not None:
            goal -= (jac-self.previous)@d.qvel/u.dt
        self.previous = jac

        # Actuator order differs from joint order on the right arm. Map
        # even the upper-body hold through the actual joint addresses.
        acc = np.zeros(m.nv)
        upper = controller.v[12:]
        acc[upper] = 120*(controller.rest[12:]-d.qpos[controller.q[12:]]) - 20*d.qvel[upper]
        target = goal-jac[:, 18:]@acc[18:]
        legs = jac[:, :18]
        # Damped least squares gives the nearly straight initial knees a
        # preferred bending direction without constraining the free base.
        prior = np.zeros(18)
        for knee in (9, 15):
            prior[knee] = 300*max(.16-d.qpos[knee+1], 0.) - 15*d.qvel[knee]
        damping = .018**2
        acc[:18] = np.linalg.solve(legs.T@legs+damping*np.eye(18), legs.T@target+damping*prior)
        return acc, jac, rotation

    def command(self, t):
        controller = self.controller
        u = controller.u
        m, d = u.model, u.data
        acc, jac, rotation = self._accelerations(t)
        mujoco.mj_fullM(m, self.mass, d.qM)
        effort = self.mass@acc + d.qfrc_bias - d.qfrc_passive
        # The first six unactuated equations give the required ground
        # wrench. Contact forces themselves are solved by MuJoCo.
        force = effort[:3].copy()
        if force[2] <= 0:
            raise ValueError("Step would require a negative ground reaction")
        torque = rotation@effort[3:6] + np.cross(d.qpos[:3], force)
        pressure = np.array([-torque[1], torque[0]]) / force[2]
        xy = d.site_xpos[self.feet, :2]
        left = np.clip((pressure[1]-xy[1, 1])/(xy[0, 1]-xy[1, 1]), 0., 1.)
        if 1.84 < t < 2.98:
            left = float(self.moving == 1)
        weights = np.array([left, 1-left])
        residual = pressure-weights@xy
        yaw = torque[2] - (pressure[0]*force[1]-pressure[1]*force[0])
        for i, site in enumerate(self.feet):
            arm = np.r_[xy[i]+residual, 0.]-d.site_xpos[site]
            moment = np.cross(arm, force)
            moment[2] += yaw
            effort -= weights[i]*jac[6+i*6:12+i*6].T@np.r_[force, moment]
        command = u.task.normalize_action(effort[controller.v])
        if not np.isfinite(command).all():
            raise ValueError("Invalid G1 command")
        self.peak_command = max(self.peak_command, float(np.abs(command).max()))
        return np.clip(command, -1., 1.).astype(np.float32)

    def measure_limits(self):
        s = self.controller
        lo, hi = s.u.model.jnt_range[s.joints[:12]].T
        q = s.u.data.qpos[s.q[:12]]
        self.min_margin = min(self.min_margin, float(np.min(np.minimum(q-lo, hi-q))))
