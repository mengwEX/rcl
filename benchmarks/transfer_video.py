"""Replay identical RCL on three bodies side by side, using separate simulations."""

import argparse
import os
import tempfile
from pathlib import Path

os.environ.setdefault("MUJOCO_GL", "egl")

import imageio_ffmpeg
import mujoco
import numpy as np
from PIL import Image, ImageDraw

from rcl.sim import Humanoid

from .render import ACCENT, BG, FG, FPS, SUB, label, marker
from .replay import lookup

WIDTH, HEIGHT = 1440, 840
PANEL, VIEW = 456, 514
MODELS = (("h1", "H1", "Position"), ("h1hand", "H1 + Shadow", "Position"),
          ("g1", "G1", "Torque"))


def describe(plans):
    if plans[0]["op"] == "stand":
        return ".body.stand(2000ms)"
    actions = [p["action"] for p in plans]
    text = [f'{a["target"]}.move({a["direction"]}, {round(a["distance_m"]*100)}cm, body, {a["ms"]}ms)'
            for a in actions]
    return "." + (text[0] if len(text) == 1 else "parallel(" + ", ".join(text) + ")")


def record(body, seed, batch, folder):
    """One off-screen render per 40 ms. Keep only camera frames on disk."""
    name, title, control = body
    frames = []
    with Humanoid("stand", name, seed) as sim:
        model = sim.u.model
        model.vis.quality.offsamples = 2
        model.vis.quality.shadowsize = 1024
        model.vis.global_.offwidth, model.vis.global_.offheight = PANEL, VIEW
        camera = mujoco.MjvCamera()
        mujoco.mjv_defaultCamera(camera)
        camera.lookat[:] = [0.12, 0.0, 0.88]
        camera.elevation, camera.azimuth, camera.distance = -8, 215, 2.58
        traces = [[], []]
        with mujoco.Renderer(model, VIEW, PANEL) as renderer:
            def capture(h, plans):
                if h.episode.ticks % 2:
                    return
                renderer.update_scene(h.u.data, camera=camera)
                scene = renderer.scene
                for side, trail in zip(("left", "right"), traces):
                    xyz = h.u.data.site(side + "_hand").xpos.copy()
                    trail.append(xyz)
                    del trail[:-13]
                    for i, pt in enumerate(trail[:-1]):
                        marker(scene, pt, 0.008, [0.01, 0.32, 0.98, (i + 1) / 14])
                    marker(scene, xyz, 0.019, [0.03, 0.41, 1.0, 1.0])
                image = Image.fromarray(renderer.render())
                path = folder / f"{name}-{len(frames)}.png"
                image.save(path, compress_level=1)
                frames.append((path, describe(plans), traces[0][-1][2], traces[1][-1][2]))

            sim.on_tick = capture
            receipt = sim.run("video", sim.observe()["snapshot"], batch["source"])
            for field in ("reports", "episode", "status", "elapsed_ms"):
                if receipt[field] != batch["result"][field]:
                    raise ValueError(f"{name} diverged at {field}")
        print(title, control, receipt["status"], len(frames), flush=True)
    return frames


def render(folder, seed, path):
    with tempfile.TemporaryDirectory() as scratch:
        recordings = [lookup(folder, (body[0], "stand", "portable", seed)) for body in MODELS]
        batches = [row["batches"][0] for row in recordings]
        if len({batch["source"] for batch in batches}) != 1:
            raise ValueError("Inputs are not identical")
        sequences = [record(body, seed, batch, Path(scratch))
                     for body, batch in zip(MODELS, batches)]
        if len({len(seq) for seq in sequences}) != 1:
            raise ValueError("Durations differ")
        output = imageio_ffmpeg.write_frames(
            str(path), (WIDTH, HEIGHT), fps=FPS, codec="libx264", quality=8, macro_block_size=1,
            output_params=["-threads", "3", "-movflags", "+faststart"])
        output.send(None)
        try:
            for i, frames in enumerate(zip(*sequences)):
                frame = Image.new("RGB", (WIDTH, HEIGHT), BG)
                draw = ImageDraw.Draw(frame)
                label(draw, (22, 17), "RCL", 30, ACCENT, True)
                label(draw, (115, 22), "One program on three humanoid configurations", 24)
                label(draw, (WIDTH-22, 25), f"STAND    SEED {seed}    {(i+1)/FPS:04.2f} s",
                      18, SUB, True, "rt")
                label(draw, (22, 74), frames[0][1], 21, ACCENT, True)
                for j, ((image_path, _, left, right), (_, title, control)) in enumerate(zip(frames, MODELS)):
                    x = 20 + j * (PANEL + 16)
                    label(draw, (x, 130), title, 24)
                    label(draw, (x+PANEL, 135), control + " control", 17, SUB, False, "rt")
                    with Image.open(image_path) as im:
                        frame.paste(im, (x, 169))
                    for k, (side, z) in enumerate((("LEFT", left), ("RIGHT", right))):
                        y = 705 + k*32
                        label(draw, (x, y+1), side, 16, SUB, True)
                        label(draw, (x+PANEL, y), f"{z*100:.1f} cm", 18, FG, True, "rt")
                        draw.rectangle((x+75, y+5, x+340, y+10), fill="#344754")
                        draw.rectangle((x+75, y+5, x+75+int(np.clip(z / 1.4, 0, 1)*265), y+10), fill=ACCENT)
                label(draw, (20, 790), "Blue markers show the measured hand sites. Bars show height above the floor.", 17, SUB)
                label(draw, (WIDTH-20, 790), "HUMANOIDBENCH    /    MUJOCO", 16, SUB, True, "rt")
                line = (i+1)*WIDTH//len(sequences[0])
                draw.rectangle((0, HEIGHT-5, line, HEIGHT), fill=ACCENT)
                output.send(frame.tobytes())
            for _ in range(FPS//2):
                output.send(frame.tobytes())
        finally:
            output.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-dir", type=Path, default=Path("results/portable"))
    parser.add_argument("--out", type=Path, default=Path("transfer.mp4"))
    parser.add_argument("--seed", type=int, default=500)
    args = parser.parse_args()
    render(args.from_dir, args.seed, args.out)
