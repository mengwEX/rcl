"""Render a genuine simulated replay, with measured telemetry, to H.264."""

import argparse
import math
import os
from functools import lru_cache
from pathlib import Path

os.environ.setdefault("MUJOCO_GL", "egl")

import imageio_ffmpeg
import mujoco as mj
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from rcl.sim import Humanoid

from .agent import case, config
from .run import evaluate

W, H, FPS = 1280, 720, 25
MAIN, TOP = 880, 72
FG, SUB, ACCENT, BG = "#f7f9fa", "#a5b3bb", "#63ebc1", "#111b23"


@lru_cache
def font(size, mono=False):
    return ImageFont.truetype("DejaVuSansMono.ttf" if mono else "DejaVuSans.ttf", size)


def label(draw, xy, text, size=18, fill=FG, mono=False, anchor="lt"):
    draw.text(xy, text, font=font(size, mono), fill=fill, anchor=anchor)


def marker(scene, pos, radius, rgba):
    geom = scene.geoms[scene.ngeom]
    mj.mjv_initGeom(geom, mj.mjtGeom.mjGEOM_SPHERE, np.full(3, radius),
                  pos, np.eye(3).ravel(), np.array(rgba, dtype=np.float32))
    scene.ngeom += 1
    return geom


def camera(sim):
    cam = mj.MjvCamera()
    mj.mjv_defaultCamera(cam)
    if sim.task == "push":
        cam.lookat[:] = [0.56, 0, 1.03]
        cam.elevation, cam.azimuth, cam.distance = -33, 231, 2.32
    elif sim.task == "stand":
        cam.lookat[:] = [0.08, 0, 0.91]
        cam.elevation, cam.azimuth, cam.distance = -8, 212, 2.56
    else:
        x, y, z = sim.episode.goal
        cam.lookat[:] = [0.51 * x, 0.51 * y, max(0.85, z * 0.55)]
        cam.elevation = -13
        cam.azimuth = math.degrees(math.atan2(y, x)) + (90 if x < 0 and y > 0 else -90)
        cam.distance = max(2.75, 1.65 + math.hypot(x, y) * 0.81)
    return cam


def caption(plans):
    if not plans:
        return ".wait", "Local control active"
    p = plans[0]
    a = p["action"]
    op = a["op"]
    if len(plans) > 1:
        actions = [item["action"] for item in plans]
        if (len(actions) == 2 and all(item["op"] == "move" for item in actions)
                and len({(item["direction"], item["distance_m"]) for item in actions}) == 1):
            return ".parallel", f'Both hands  /  {a["direction"]}  {a["distance_m"]*100:.0f} cm'
        return ".parallel", f"{len(actions)} simultaneous actions"
    key = f'.{a["target"]}.{op}'
    if op == "path":
        return key, f'Point {p["index"]+1} / {len(a["points"])}   linear'
    if op == "reach":
        if "ref" in a:
            return key, f'{a["ref"]}   {a["ms"]}ms'
        x, y, z = p["target"]
        return key, f'{x:.2f}  {y:.2f}  {z:.2f}  /  {a["mode"]}'
    if op == "move":
        return key, f'{a["direction"]}   {a["distance_m"]*100:.0f} cm   {a["ms"]}ms'
    if op == "curl":
        return key, f'{a["fraction"]*100:.0f}%   {a["ms"]}ms'
    return key, f'{a["ms"]}ms'


class Recorder:
    def __init__(self, sim, variant, output, seconds, still=None):
        self.variant, self.output = variant, output
        self.until = int(seconds * 50)
        self.still = still
        self.trail = []
        m = sim.u.model
        # Visualization-only changes; the physics model and task stay untouched.
        m.vis.quality.shadowsize, m.vis.quality.offsamples = 1536, 2
        m.vis.global_.offwidth, m.vis.global_.offheight = MAIN, H - TOP - 48
        self.renderer = mj.Renderer(m, H - TOP - 48, MAIN)
        self.cam = camera(sim)
        self.last = None

    def close(self):
        self.renderer.close()

    def draw_scene(self, sim, hand):
        self.renderer.update_scene(sim.u.data, camera=self.cam)
        scene, e = self.renderer.scene, sim.episode
        if e.goal is not None:
            marker(scene, e.goal, 0.05, [0.02, 0.74, 0.48, 0.7])
            if e.task == "push":
                for i in range(32):
                    angle = i * math.pi / 16
                    marker(scene, [e.goal[0] + 0.05 * math.cos(angle),
                                   e.goal[1] + 0.05 * math.sin(angle), 0.904], 0.006,
                           [0.03, 0.65, 0.33, 1])
            self.trail.append(hand.copy())
            self.trail = self.trail[-16:]
            for j, pos in enumerate(self.trail):
                marker(scene, pos, 0.009, [0.1, 0.44, 1.0, (j + 1) / 16])
            marker(scene, hand, 0.021, [0.1, 0.44, 1.0, 1.0])
        return Image.fromarray(self.renderer.render())

    def __call__(self, sim, plans):
        u, e = sim.u, sim.episode
        if e.ticks > self.until or (e.ticks % 2 and not e.done):
            return
        hand = u.robot.left_hand_position()
        frame = Image.new("RGB", (W, H), BG)
        frame.paste(self.draw_scene(sim, hand), (0, TOP))
        draw = ImageDraw.Draw(frame)
        label(draw, (28, 21), "RCL", 30, ACCENT, True)
        label(draw, (110, 27), "Robot Control Language   /   HumanoidBench", 20)
        label(draw, (W-28, 28), f'{sim.robot.upper()}     SEED {e.seed}     {e.ticks/50:05.2f} s', 17,
              SUB, True, "rt")
        x = MAIN + 30
        label(draw, (x, 101), "TASK    /    " + self.variant.upper(), 17, ACCENT, True)
        label(draw, (x, 141), {"stand":"Standing", "push":"Push the box", "reach":"Reach target"}[e.task], 35)
        label(draw, (x, 225), "RCL    /    REPLAY", 16, SUB, True)
        name, details = caption(plans)
        label(draw, (x, 260), name, 22, FG, True)
        label(draw, (x, 298), details, 18, ACCENT, True)
        draw.line((x, 350, W-30, 350), fill="#394951", width=1)
        values = [("Head height", f'{u.robot.head_height():.3f} m')]
        if e.task == "reach":
            values += [("Hand to target", f"{e.distance*100:.1f} cm"),
                       ("Inside 5 cm", f'{e.inside*100/e.ticks:.1f}%')]
        if e.task == "push":
            values += [("Box to target", f"{e.distance*100:.1f} cm"),
                       ("Contact samples", f"{e.hand_contacts} ticks")]
        if e.task == "stand":
            values += [("Left hand Z", f"{hand[2]:.3f} m"),
                       ("Right hand Z", f"{u.robot.right_hand_position()[2]:.3f} m")]
        for i, (key, value) in enumerate(values):
            y = 382 + 48*i
            label(draw, (x,y), key, 18, SUB)
            label(draw, (W - 30, y), value, 19, FG, True, "rt")
        label(draw, (x, 553), "RETURN    /    PASS BAR" if not e.done else
              ("EPISODE PASSED" if e.total >= e.threshold else "EPISODE FAILED"), 16, SUB, True)
        label(draw, (x, 587), f"{e.total:.1f} / {e.threshold}", 25, FG, True)
        draw.rectangle([x, 633, W-30, 638], fill="#394951")
        amount = max(0, min(1, e.total / e.threshold))
        if amount:
            draw.rectangle([x, 633, x + amount * (W - 30 - x), 638], fill=ACCENT)
        legend = "Measured hand sites" if e.task == "stand" else "Blue = left hand site      Green = 5 cm target"
        label(draw, (28, 689), legend, 16, SUB)
        label(draw, (W-28, 689), "MUJOCO     500 Hz   /   CONTROL     50 Hz", 15, SUB, True, "rt")
        self.output.send(frame.tobytes())
        self.last = frame
        if self.still and (e.ticks == self.still[0] or (e.done and e.ticks < self.still[0])):
            frame.save(self.still[1])


def video_writer(path):
    output = imageio_ffmpeg.write_frames(
        str(path), (W,H), fps=FPS, codec="libx264", quality=8, macro_block_size=1,
        output_params=["-threads", "3", "-movflags", "+faststart"])
    output.send(None)
    return output


def render(cases, path, seconds, still=None):
    output = video_writer(path)
    try:
        for robot, task, variant, seed in cases:
            with Humanoid(task, robot, seed, **config(task, variant)) as sim:
                recorder = Recorder(sim, variant, output, seconds, still=still)
                try:
                    sim.on_tick = recorder
                    record = evaluate(sim, variant)
                    print(robot, task, variant, seed, record["stats"]["episode_return"], flush=True)
                    if recorder.last:
                        for _ in range(FPS//2):
                            output.send(recorder.last.tobytes())
                finally:
                    recorder.close()
    finally:
        output.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=case, nargs="+", help="robot/task/variant/seed")
    parser.add_argument("--out", type=Path, default=Path("replay.mp4"))
    parser.add_argument("--seconds", type=float, default=20, help="Maximum shown per episode")
    parser.add_argument("--still", type=int, help="Also save a PNG at this even-numbered tick")
    args = parser.parse_args()
    render(args.cases, args.out, args.seconds, (args.still, args.out.with_suffix(".png")) if args.still else None)
