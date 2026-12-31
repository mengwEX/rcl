"""Episode-local operator for the dual X5. No task names, simulator access or demonstrations."""

import json
import math
from collections import deque

import numpy as np
from PIL import Image

from rcl import RCLError, compile_rcl, dual
from rcl.compact import catalog, expand
from rcl.language import DIRECTIONS
from rcl.pose import angle

TICK = 40
LOW = [-1.2, -1.2, -0.2]
HIGH = [1.2, 1.2, 1.9]
CAMERAS = ("cam_head", "cam_left_wrist", "cam_right_wrist")
SYSTEM = """Operate a simulated dual-arm workcell. Read the current instruction and the RGB views.
Use only the advertised compact/0.4 calls. Write an executable program, no prose, no Markdown.
The tool is link6, about 145 mm behind the fingertips along the tool's local X direction.
The world has Z up. The body faces world +Y. Body right is world +X, left is -X, back is -Y.
Read positions in world mm and orientations as xyzw. Directions are forward, back, left, right, up and down.
Up means lift or raise (+Z). Down means lower (-Z). Rotations use a body axis x, y or z through the tool.
Closure is an absolute percentage, 0 for open through 100 for closed. Use bare numbers without units.
Copy the entire name from a signature, including the side and the tool or gripper. Example calls:
right.tool.move_mm(down,20)
left.tool.rotate_deg(z,10)
left.gripper.curl_pct(60)
Timing is part of the instruction. "Simultaneously", "at the same time" and "同时" require ONE
parallel group on ONE line, e.g. parallel(left.gripper.curl_pct(30),right.gripper.curl_pct(70))
A newline means AFTER completion. Use a dot or newline only for sequential actions.
The examples illustrate syntax only. Use the requested sides, directions, values and order.
Keep moves small, inspect the new view and adjust. Command tracking does not establish grasp or task success.
If more information is needed, wait_ms(320) holds the current pose."""


def state_from_rows(rows):
    a = np.asarray(rows, dtype=np.float64)
    if a.shape != (2, 8) or not np.isfinite(a).all():
        raise ValueError("Invalid X5 observation")
    result = {}
    for side, row in zip(dual.SIDES, a):
        q = row[[4, 5, 6, 3]]
        norm = math.hypot(*q)
        if norm < 1e-7:
            raise ValueError("Missing orientation")
        result[side] = dict(position_m=row[:3].tolist(), orientation_xyzw=(q/norm).tolist(),
                            fraction=1-float(np.clip(row[7], 0, 1)))
    return result


def as_array(state):
    result = []
    for side in dual.SIDES:
        v = state[side]
        x, y, z, w = v["orientation_xyzw"]
        result.extend([*v["position_m"], w, x, y, z, 1-v["fraction"]])
    return np.asarray(result, dtype=np.float32)


def capabilities(state):
    tree = dual.observe(state, robot="arx_x5", tick_ms=TICK, low_m=LOW, high_m=HIGH,
                        tolerance_m=0.015, tolerance_rad=0.1, tolerance_fraction=0.08)
    tree["scene"]["body_yaw_rad"] = math.pi/2
    for node in tree["nodes"]:
        for cap in node["actions"].values():
            cap.update(min_ms=320, max_ms=2000)
        if node["role"] != "tool":
            continue
        pose = node["actions"]["pose"]
        base = dict(locks=pose["locks"], min_ms=320, max_ms=2000, enabled=True)
        node["actions"].update(
            reach=dict(base, frame="world", low_m=LOW, high_m=HIGH, modes=["linear"], tolerance_m=0.015),
            move=dict(base, frame="body", directions=list(DIRECTIONS), max_m=0.16, tolerance_m=0.015),
            rotate=dict(base, frame="body", axes=["x", "y", "z"], max_rad=math.pi/2, tolerance_rad=0.1))
    return tree


def prompt(tree, detail, images, memory):
    view = {}
    for side, values in dual.read_states(tree).items():
        view[side] = dict(mm=[round(v*1000, 1) for v in values["position_m"]],
                          xyzw=[round(v, 6) for v in values["orientation_xyzw"]],
                          closure_reading_pct=round(100*values["fraction"], 1))
    available = {spec["signature"]: spec["ms"] for key, spec in catalog(tree)["calls"].items()
                 if key.split(".")[-1] not in ("reach", "offset_mm")}
    text = {"instruction": detail, "reading": view, "calls_default_ms": available,
            "max_move_mm": 160, "max_rotation_deg": 90, "recent": list(memory)}
    parts = []
    for camera in CAMERAS:
        if camera in images:
            parts.append({"type": "text", "text": camera})
            image = Image.fromarray(images[camera])
            image.thumbnail((640, 480))
            parts.append({"type": "image", "image": image})
    parts.append({"type": "text", "text": json.dumps(text, ensure_ascii=False, separators=(",", ":"))})
    return [{"role": "system", "content": [{"type": "text", "text": SYSTEM}]},
            {"role": "user", "content": parts}]


def target_group(start, group, scene):
    resolved = dual.cartesian_group(start, group, scene)
    for a in resolved.get("do", []):
        if a["op"] == "pose":
            side = a["target"].split(".")[0]
            if not all(lo <= x <= hi for lo, x, hi in zip(LOW, a["position_m"], HIGH)):
                raise RCLError("LIMIT", "Tool outside the advertised workcell")
            if math.dist(start[side]["position_m"], a["position_m"]) > a["ms"]*0.0006:
                raise RCLError("LIMIT", "Use a smaller translation or more time")
    return resolved


def check_steps(steps, tree):
    state = dual.read_states(tree)
    for group in steps:
        resolved = target_group(state, group, tree["scene"])
        for goal in dual.sample_group(state, resolved, TICK):
            state = goal


def preflight(source, tree):
    full = expand(source, tree)
    steps = compile_rcl(full)["steps"]
    check_steps(steps, tree)
    return full, steps


def residuals(actual, goal, group):
    errors, ok = {}, True
    for action in group.get("do", []):
        name = action["target"]
        side = name.split(".")[0]
        a, g = actual[side], goal[side]
        if action["op"] == "curl":
            error = abs(a["fraction"]-g["fraction"])
            # The gripper field may represent commanded aperture.
            errors[name] = {"reading_pp": round(100*error, 2)}
            ok &= error <= 0.08
        else:
            dist = math.dist(a["position_m"], g["position_m"])
            rot = angle(a["orientation_xyzw"], g["orientation_xyzw"])
            errors[name] = {"mm": round(1000*dist, 2), "deg": round(math.degrees(rot), 2)}
            ok &= dist <= 0.015 and rot <= 0.1
    return dict(within_reference=bool(ok), errors=errors)


class Episode:
    """Pause between groups for new observations. An error cancels the remaining groups."""

    def __init__(self):
        self.pending = deque()
        self.queue = deque()
        self.memory = deque(maxlen=4)
        self.last = None
        self.source = None
        self.canonical = None
        self.state = None
        self.scope = None

    def observe(self, state, detail, images):
        # An observation can arrive between two ticks inside a returned chunk.
        # Invalidate now, even if the original inputs return before plan_next.
        scope = (detail, "cam_head" in images)
        if self.scope is not None and self.scope != scope:
            if self.last is not None:
                self.memory.append(dict(program=self.source, interrupted=dict(
                    instruction_changed=self.scope[0] != detail,
                    head_availability_changed=self.scope[1] != scope[1],
                    pending_ticks=len(self.pending), queued_groups=len(self.queue))))
            self.pending.clear()
            self.queue.clear()
            self.last = self.source = self.canonical = None
        self.scope = scope
        self.state, self.detail, self.images = state, detail, images

    def observation_tree(self):
        return capabilities(self.state)

    def messages(self, tree):
        return prompt(tree, self.detail, self.images, self.memory)

    def plan_next(self, operator):
        if self.pending:
            return
        if self.state is None:
            raise ValueError("Missing current observation")
        tree = self.observation_tree()
        if self.last is not None:
            report = residuals(self.state, *self.last)
            self.memory.append(dict(program=self.source, **report))
            if not report["within_reference"]:
                self.queue.clear()
            self.last = None
        # A diagnostic client with no official instruction can only exercise hold.
        if not self.detail or "cam_head" not in self.images:
            self.queue.clear()
            self.pending.extend([as_array(self.state)]*8)
            return
        try:
            if not self.queue:
                self.source = operator.generate(self.messages(tree)).raw
                self.canonical = None
                self.canonical, steps = preflight(self.source, tree)
                self.queue.extend(steps)
            group = self.queue.popleft()
            resolved = target_group(self.state, group, tree["scene"])
            samples = list(dual.sample_group(self.state, resolved, TICK))
            self.pending.extend(as_array(s) for s in samples)
            self.last = (samples[-1], group)
        except RCLError as error:
            self.memory.append(dict(program=self.source, rejected=error.detail))
            self.queue.clear()
            self.pending.extend([as_array(self.state)]*8)
