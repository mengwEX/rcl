"""Opt-in body/draft adapter for independent HumanoidBench Stand simulations."""

import math
import re
from copy import deepcopy
from uuid import uuid4

import mujoco
import numpy as np

from ..body import SYNTAX, compile_body, preview_angles, resolve_angles
from ..compact import COMPACT
from ..language import RCLError
from .robot import Humanoid

FINGERS = {"FF": "index", "MF": "middle", "RF": "ring", "LF": "little", "TH": "thumb"}
G1_DIGITS = dict(
    zip(
        ["zero", "one", "two", "three", "four", "five", "six"],
        (
            "thumb.j1",
            "thumb.j2",
            "thumb.j3",
            "index.j1",
            "index.j2",
            "middle.j1",
            "middle.j2",
        ),
        strict=True,
    )
)


def semantic_path(name):
    """Preserve device digit numbering where the mechanical chains differ."""
    shadow = re.fullmatch(r"([lr])h_([A-Z]{2})J([1-5])", name)
    if shadow:
        side, part, index = shadow.groups()
        prefix = "left" if side == "l" else "right"
        if part == "WR":
            return f"{prefix}.wrist.j{index}"
        return f"{prefix}.hand.{FINGERS[part]}.j{index}"
    name = name.removesuffix("_joint")
    if name == "torso":
        return "torso.yaw"
    side, part = name.split("_", 1)
    if part in G1_DIGITS:
        return side + ".hand." + G1_DIGITS[part]
    if part in ("elbow", "knee", "ankle"):
        part += "_pitch"
    return side + "." + part.replace("_", ".")


def _position(body):
    return {"xyz_mm": (body.xpos * 1000).tolist(), "xyzw": body.xquat[[1, 2, 3, 0]].tolist()}


class Body:
    """One model, one writer. No hardware, host eval or simulator state patching."""

    def __init__(self, robot="h1hand", seed=0):
        self.sim = Humanoid("stand", robot, seed, fingertips=robot == "h1hand", finger_names=robot == "h1hand")
        self._history = {}
        self._ids = {}
        self._act = {}
        self._stopped = False
        try:
            h = self.sim
            init = h.run("settle", h.observe()["snapshot"], "body.stand(2000ms)", syntax=COMPACT)
            if init["status"] != "succeeded":
                raise RuntimeError("Stand initialization failed")
            m = h.u.model
            self._act = {
                int(m.actuator_trnid[i, 0]): i
                for i in range(m.nu)
                if m.actuator_trntype[i] == mujoco.mjtTrn.mjTRN_JOINT
            }
            for j in range(m.njnt):
                if m.jnt_type[j] == mujoco.mjtJoint.mjJNT_HINGE:
                    key = semantic_path(m.joint(j).name)
                    if key in self._ids:
                        raise ValueError("Ambiguous joint mapping")
                    self._ids[key] = j
            self._gap_pairs = {}
            if robot == "h1hand":
                for side in ("left", "right"):
                    geoms = []
                    for digit in ("th", "ff"):
                        body = m.body(side[0] + "h_" + digit + "distal").id
                        (geom,) = np.flatnonzero((m.geom_bodyid == body) & (m.geom_contype != 0))
                        geoms.append(int(geom))
                    self._gap_pairs[side + ".hand.thumb_index"] = geoms
            self._snapshot = uuid4().hex
        except BaseException:
            self.close()
            raise

    def close(self):
        self.sim.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _joints(self):
        h = self.sim
        m, d = h.u.model, h.u.data
        rows = {}
        for path, j in self._ids.items():
            axis = m.joint(j)
            leaf = int(m.jnt_bodyid[j])
            parent = int(m.body_parentid[leaf])
            low, high = np.rad2deg(axis.range)
            leg = path.split(".")[1] in ("ankle", "hip", "knee")
            reason = None
            if j not in self._act:
                reason = "coupled"
            elif leg:
                if h.robot != "g1" or not path.endswith(".pitch"):
                    reason = "balance"
                else:
                    low, high = max(low, -12), min(high, 12)
            if self._stopped:
                reason = "session_stopped"
            rows[path] = {
                "native": axis.name,
                "parent": m.body(parent).name,
                "child": m.body(leaf).name,
                "axis_local": axis.axis.tolist(),
                "deg": math.degrees(d.qpos[m.jnt_qposadr[j]]),
                "rate_actual_deg_s": math.degrees(d.qvel[m.jnt_dofadr[j]]),
                "min_deg": float(low),
                "max_deg": float(high),
                "rate_deg_s": 20 if leg else 90,
                "tolerance_deg": 2.0,
                "writable": not reason,
                "reason": reason,
                "locks": [path],
            }
            if path.endswith(".knee.pitch"):
                rows[path]["flexion_sign"] = 1
            elif h.robot == "g1" and re.fullmatch(r"(left|right)\.hand\.(index|middle)\.j[12]", path):
                # The two hands use opposite tendon travel for positive closure.
                rows[path]["flexion_sign"] = -1 if path.startswith("left.") else 1
            elif h.robot == "h1hand" and re.fullmatch(
                r"(left|right)\.hand\.(index|middle|ring|little)\.j3", path
            ):
                rows[path]["flexion_sign"] = 1
        return rows

    def _gaps(self):
        u = self.sim.u
        return {
            name: 1000 * mujoco.mj_geomDistance(u.model, u.data, a, b, 1.0, None)
            for name, (a, b) in self._gap_pairs.items()
        }

    def _gap_slopes(self, joints):
        """Local distance Jacobian at the closest points. No perturbation of live state."""
        m, d = self.sim.u.model, self.sim.u.data
        slopes = {}
        for name, (a, b) in self._gap_pairs.items():
            segment = np.zeros(6)
            gap = mujoco.mj_geomDistance(m, d, a, b, 1.0, segment)
            if gap <= 1e-6 or gap >= 1.0:
                continue
            normal = (segment[3:] - segment[:3]) / gap
            ja, jb = np.empty((3, m.nv)), np.empty((3, m.nv))
            mujoco.mj_jac(m, d, ja, None, segment[:3], int(m.geom_bodyid[a]))
            mujoco.mj_jac(m, d, jb, None, segment[3:], int(m.geom_bodyid[b]))
            gradient = (normal @ (jb - ja)) * (1000 * math.pi / 180)
            entries = {}
            for key, joint in self._ids.items():
                value = float(gradient[m.jnt_dofadr[joint]])
                if joints[key]["writable"] and abs(value) >= 0.001:
                    entries[key] = round(value, 5)
            slopes[name] = entries
        return slopes

    def observe(self):
        h = self.sim
        view = h.observe()
        joints = self._joints()
        m, d = h.u.model, h.u.data
        links = {m.body(i).name: _position(d.body(i)) for i in range(1, m.nbody) if m.body(i).name}
        sites, contacts = {}, {}
        for side in ("left", "right"):
            key = side + ".knee.pitch"
            sites[side + ".shin"] = {"link": joints[key]["child"], "joint": key}
        for node in view["nodes"]:
            name = node["path"]
            if node["role"] == "foot":
                contacts[name] = node["state"]["contact"]
            if node["role"] not in ("hand", "finger"):
                continue
            site = sites[name] = {"state": node["state"]}
            if name in view["scene"]["sites"]:
                site["world_mm"] = [x * 1000 for x in view["scene"]["sites"][name]["position_m"]]
            side = name.split(".")[0]
            for op, cap in node["actions"].items():
                if op == "move":
                    # The hand site uses arm IK. Only the pad controller also needs the
                    # measured hand frame and the index tendons. Other digits are independent.
                    prefixes = (side + ".elbow.", side + ".shoulder.", side + ".wrist.")
                    if node["role"] == "finger":
                        prefixes += (name + ".",)
                    locks = [k for k in joints if k.startswith(prefixes)]
                    dirs = {k: k for k in cap["directions"]}
                    dirs.update(cap.get("direction_names", {}))
                    site["shift_mm"] = {
                        "frame": cap["frame"],
                        "directions": dirs,
                        "locks": locks,
                        "min": 1000 * cap.get("min_m", 0.000001),
                        "max": 1000 * cap["max_m"],
                        "min_ms": cap["min_ms"],
                        "max_ms": cap["max_ms"],
                        "tolerance_mm": 1000 * cap["tolerance_m"],
                    }
                if op == "curl":
                    site["curl_pct"] = {
                        "min": 0,
                        "max": 100,
                        "tolerance_pct": 100 * cap["tolerance_fraction"],
                        "min_ms": cap["min_ms"],
                        "max_ms": cap["max_ms"],
                        "locks": [k for k in joints if k.startswith(name + ".")],
                    }
        return {
            "syntax": SYNTAX,
            "robot": h.robot,
            "snapshot": self._snapshot,
            "tick_ms": 20,
            "min_ms": 100,
            "time_ms": h.episode.ticks * 20,
            "remaining_ms": 0 if self._stopped else view["scene"]["remaining_ms"],
            "joints": joints,
            "sites": sites,
            "contacts": contacts,
            "gaps_mm": self._gaps(),
            "gap_slopes_mm_per_deg": self._gap_slopes(joints),
            "links_world": links,
        }

    def _compile(self, snapshot, source):
        if snapshot != self._snapshot:
            raise RCLError("STALE", "Read a fresh snapshot")
        if self._stopped:
            raise RCLError("STOPPED", "Stand session ended")
        view = self.observe()
        plan = compile_body(source, view)
        preview_angles(plan, view)
        return plan

    def check(self, snapshot, source):
        try:
            return {"status": "valid", "plan": self._compile(snapshot, source)}
        except RCLError as e:
            return {"status": "rejected", "error": e.detail}

    def _joint_targets(self, desired):
        h = self.sim
        c, u = h.controller, h.u
        for key, deg in desired.items():
            joint = self._ids[key]
            actuator = self._act[joint]
            if ".elbow." in key or ".shoulder." in key:
                c.targets.pop(key.split(".")[0], None)
            value = math.radians(deg)
            if h.robot == "g1":
                c.rest[actuator] = value
            else:
                dof = u.model.jnt_dofadr[joint]
                bias = u.data.qfrc_bias[dof] / u.model.actuator_gainprm[actuator, 0]
                c.control[actuator] = np.clip(value + bias, *u.model.actuator_ctrlrange[actuator])

    def _execute(self, group, step, result):
        h = self.sim
        joints = self._joints()
        op, line = group["op"], group["line"]
        if op == "require_contact":
            if not self.observe()["contacts"][group["path"]]:
                raise RCLError("CONTACT", "No measured foot contact", line=line)
            return
        if op == "require_gap_mm":
            actual = self._gaps()[group["path"]]
            if not group["low"] <= actual <= group["high"]:
                raise RCLError("GUARD", "Gap outside interval", line=line, path=group["path"], actual_mm=actual)
            return
        if op == "require_deg":
            actual = joints[group["path"]]["deg"]
            if abs(actual - group["value"]) > group["tolerance"]:
                raise RCLError("GUARD", "Angle outside tolerance", line=line, actual_deg=actual)
            return
        goals = resolve_angles(group, joints)
        ms = group["ms"]
        plans = []
        for item in group["targets"]:
            key = item["path"]
            if key in goals:
                continue
            if item["op"] == "shift_mm":
                action = {
                    "op": "move",
                    "target": key,
                    "ms": ms,
                    "frame": item["frame"],
                    "direction": item["direction"],
                    "requested_direction": item["requested_direction"],
                    "distance_m": item["value"] / 1000,
                }
            else:
                action = {"op": "curl", "target": key, "ms": ms, "fraction": item["value"] / 100}
            plans.append(h._plan(action, step))
        count = ms // 20
        ranges = {key: [v, v] for key, v in self._gaps().items()}
        for i in range(count):
            alpha = min(1.0, (i + 1) / (count * 0.75))
            self._joint_targets({k: joints[k]["deg"] * (1 - alpha) + a * alpha for k, a in goals.items()})
            h._tick(plans, i)
            result["elapsed_ms"] += 20
            for key, value in self._gaps().items():
                lo, hi = ranges[key]
                ranges[key] = [min(lo, value), max(hi, value)]
            if (
                h.episode.done
                or h.episode.support(h.u) != "both"
                or h.u.robot.torso_upright() < 0.9
                or h.u.robot.head_height() < h.controller.min_head_m
                or not np.isfinite(h.u.data.qpos).all()
            ):
                self._stopped = True
                h._refresh()
                raise RCLError("SUPPORT", "Episode ended or standing envelope lost", line=line)
        h._refresh()
        after = self._joints()
        reports = [h._report(plan, step, 0, False) for plan in plans]
        for key, goal in goals.items():
            actual = after[key]["deg"]
            error = abs(actual - goal)
            tol = after[key]["tolerance_deg"]
            reports.append(
                {
                    "step": step,
                    "path": key,
                    "goal": goal,
                    "actual": actual,
                    "unit": "deg",
                    "error": error,
                    "tolerance": tol,
                    "status": "succeeded" if error <= tol else "failed",
                }
            )
        if op == "hold":
            reports.append({"step": step, "elapsed_ms": ms, "status": "succeeded", "op": "hold"})
        for report in reports:
            report.update(line=line, duration_ms=ms)
            if "path" in report:
                report["start_deg"] = joints[report["path"]]["deg"]
                report["delta_deg"] = report["actual"] - report["start_deg"]
        if self._gap_pairs:
            result["measurements"].append({"step": step, "gaps_mm": self._gaps(), "gap_ranges_mm": ranges})
        result["reports"].extend(reports)
        if any(r["status"] != "succeeded" for r in reports):
            raise RCLError("OUT_OF_TOLERANCE", "Remaining groups cancelled", line=line)

    def run(self, request_id, snapshot, source):
        result = {
            "request_id": request_id,
            "before": snapshot,
            "after": self._snapshot,
            "status": "rejected",
            "elapsed_ms": 0,
            "reports": [],
            "measurements": [],
        }
        if not isinstance(request_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", request_id):
            return dict(result, error={"code": "BAD_ID"})
        if request_id in self._history:
            key, previous = self._history[request_id]
            return (
                deepcopy(previous) if key == (snapshot, source) else dict(result, error={"code": "ID_CONFLICT"})
            )
        try:
            plan = self._compile(snapshot, source)
            self._snapshot = result["after"] = uuid4().hex
            result["status"] = "failed"
            for i, group in enumerate(plan["groups"]):
                self._execute(group, i, result)
            result["status"] = "succeeded"
        except RCLError as e:
            result["error"] = e.detail
        except BaseException:
            self._stopped = True
            raise
        self._history[request_id] = ((snapshot, source), deepcopy(result))
        return result


def main():
    import argparse
    import json
    import sys
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--robot", choices=("h1hand", "h1", "g1"), default="h1hand")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("action", choices=("tree", "check", "run"))
    parser.add_argument("file", nargs="?", help="Body program, or - for stdin")
    args = parser.parse_args()
    if (args.action == "tree") != (args.file is None):
        parser.error("Only check and run take a required program file")
    with Body(args.robot, args.seed) as device:
        result = device.observe()
        if args.file:
            source = sys.stdin.read(8193) if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
            if args.action == "check":
                result = device.check(result["snapshot"], source)
            else:
                result = device.run("cli", result["snapshot"], source)
        print(json.dumps(result, allow_nan=False, indent=2))
        return int(result.get("status") in ("failed", "rejected"))


if __name__ == "__main__":
    raise SystemExit(main())
