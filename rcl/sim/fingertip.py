"""Short free-space index-pad translations on the HumanoidBench H1Hand."""

import mujoco
import numpy as np

from ..language import RCLError


def _pad_vertex(model, body):
    # Distal +Z points out along the finger, -Y faces the gripping surface.
    # Pick one fixed vertex of the actual collision mesh, in distal coordinates.
    (geom,) = np.flatnonzero((model.geom_bodyid == body) & (model.geom_contype != 0))
    mesh = model.geom_dataid[geom]
    if model.geom_type[geom] != mujoco.mjtGeom.mjGEOM_MESH or mesh < 0:
        raise ValueError("Expected an H1Hand distal collision mesh")
    first = model.mesh_vertadr[mesh]
    points = model.mesh_vert[first:first + model.mesh_vertnum[mesh]]
    rot = np.empty(9)
    mujoco.mju_quat2Mat(rot, model.geom_quat[geom])
    local = points @ rot.reshape(3, 3).T + model.geom_pos[geom]
    return local[np.argmax(local @ [0., -0.6, 1.])].copy()


class IndexPad:
    """Use knuckle flexion and abduction. The distal tendon stays released."""

    def __init__(self, u, side):
        m = u.model
        prefix = side[0] + "h_"
        self.side, self.data = side, u.data
        self.name = side + "_index_pad"
        self.body = m.body(prefix + "ffdistal").id
        self.offset = _pad_vertex(m, self.body)
        self.palm = m.body(prefix + "palm").id
        self.ids = [m.actuator(prefix + "A_FFJ" + j).id for j in ("3", "4")]
        self.tendon = m.actuator(prefix + "A_FFJ0").id
        joints = m.actuator_trnid[self.ids, 0]
        self.q, self.v = m.jnt_qposadr[joints], m.jnt_dofadr[joints]
        self.limits = m.actuator_ctrlrange[self.ids].T
        self.jac = np.empty((3, m.nv))

    def capability(self, *, finger_names=False):
        # The palm frame is right-handed even when the two hands face up.
        outward = "right" if self.side == "left" else "left"
        cap = dict(enabled=True, locks=[self.side + ".hand"], frame="hand",
                   directions=["up", "down", outward], min_m=0.004, max_m=0.012,
                   tolerance_m=0.0015, min_ms=600, default_ms=800, max_ms=1600)
        if finger_names:
            cap["direction_names"] = {"toward_palm": "down", "toward_back": "up", "away_from_middle": outward}
        return cap

    def frame(self):
        # In palm-body coordinates RCL forward, left and up are +Z, +X, +Y.
        return self.data.xmat[self.palm].reshape(3, 3)[:, [2, 0, 1]]

    def orientation(self, body):
        quat = np.empty(4)
        mujoco.mju_mat2Quat(quat, (body.T @ self.frame()).ravel())
        return quat[[1, 2, 3, 0]].tolist()

    def position(self):
        d = self.data
        return d.xpos[self.body] + d.xmat[self.body].reshape(3, 3) @ self.offset

    def _inverse(self, model):
        mujoco.mj_jac(model, self.data, self.jac, None, self.position(), self.body)
        j = self.jac[:, self.v]
        return np.linalg.solve(j.T @ j + 1e-5 * np.eye(2), j.T)

    def check(self, controller, episode, displacement, step):
        u = controller.u
        if (episode.ticks < 100 or episode.support(u) != "both"
                or u.robot.head_height() < controller.min_head_m
                or u.robot.torso_upright() < 0.9):
            raise RCLError("UNREACHABLE", "Settle for 2000ms and stand in double support first", step=step,
                           target=self.side + ".hand.index")
        q = self.data.qpos[self.q]
        goal = q + self._inverse(u.model) @ displacement
        if (abs(controller.control[self.tendon]) > 1e-6
                or abs(self.data.actuator_length[self.tendon]) > 0.04
                or np.any(np.abs(q) > 0.18) or np.any(goal < self.limits[0]) or np.any(goal > self.limits[1])):
            raise RCLError("UNREACHABLE", "Index pad outside its calibrated open posture", step=step,
                           target=self.side + ".hand.index")

    def guide(self, controller, plan, target):
        # Track the opening pad location as if it still belonged to the palm.
        # The finger may then move without fighting a large change of hand axes.
        origin = self.data.site(self.side + "_hand").xpos
        rotation = self.frame() @ plan["rotation"].T
        virtual = origin + rotation @ (plan["start"] - plan["anchor"])
        controller.palm_guides[self.side] = (self.palm, virtual, plan["start"])
        moving_goal = origin + rotation @ (target - plan["anchor"])
        return 0.65 * target + 0.35 * moving_goal

    def servo(self, controller, target):
        correction = self._inverse(controller.u.model) @ (target - self.position())
        control = controller.control[self.ids] + np.clip(0.65 * correction, -0.02, 0.02)
        controller.control[self.ids] = np.clip(control, *self.limits)
