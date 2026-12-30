"""Replay one gain and one regression under the same H1Hand camera at 25 fps."""

import argparse
from pathlib import Path

import imageio_ffmpeg
import mujoco
from PIL import Image, ImageDraw

from benchmarks.render import ACCENT, BG, FG, FPS, SUB, label, marker
from rcl.compact import COMPACT
from rcl.sim import Humanoid

from .report import read, require
from .rsi import ROOT, baseline

DIMS = (1440, 900)
SIZE = (668, 390)
GOLD, CORAL, PANEL = "#ffc778", "#ffab9c", "#1d2c38"
PROMPTS = {
    2210: "Stand for 2 s. Raise the left hand 55 mm, then curl the right index finger to 45%.",
    2298: "Stand for 2 s. Move the right hand 65 mm left, then the left hand 35 mm right. Finally curl the right middle finger to 35%.",
}
NOTES = {
    2210: ("Extra 55 mm lift during finger closure", "One lift followed by one finger curl"),
    2298: ("Correct order and right middle finger", "Reversed order and wrong finger side"),
}
METHODS = ("Original guide", "Candidate 2")


def record(seed, row):
    frames = []
    with Humanoid("stand", "h1hand", seed) as sim:
        model = sim.u.model
        model.vis.quality.offsamples = 2
        model.vis.quality.shadowsize = 1024
        model.vis.global_.offwidth, model.vis.global_.offheight = SIZE
        camera = mujoco.MjvCamera()
        mujoco.mjv_defaultCamera(camera)
        camera.lookat[:] = [0.1, 0, 1.21]
        camera.elevation, camera.azimuth, camera.distance = -5, 187, 1.78
        with mujoco.Renderer(model, SIZE[1], SIZE[0]) as renderer:
            def capture(h, plans):
                if h.episode.ticks % 2:
                    return
                renderer.update_scene(h.u.data, camera=camera)
                telemetry = []
                for side, tint in (("left", [0.19, 0.99, 0.78, 1.0]), ("right", [1.0, 0.55, 0.06, 1.0])):
                    site = h.u.data.site(side+"_hand").xpos.copy()
                    marker(renderer.scene, site, 0.018, tint)
                    finger = "index" if seed == 2210 else "middle"
                    fraction = h.controller.closure(side+".hand."+finger)
                    telemetry.append((site[2], fraction))
                frames.append((Image.fromarray(renderer.render()), telemetry))
            sim.on_tick = capture
            source = row["generation"]["raw"]
            receipt = sim.run("gesture", sim.observe()["snapshot"], source, syntax=COMPACT)
            for key in ("before", "after"):
                del receipt[key]
            require(receipt == row["receipt"], f"Physics changed at {seed}")
    return frames


def draw(seed, pair, samples, index, phase):
    image = Image.new("RGB", DIMS, BG)
    pen = ImageDraw.Draw(image)
    label(pen, (36, 22), "RCL", 25, ACCENT, True)
    label(pen, (118, 25), "H1Hand    /    RUA    /    Qwen3-VL-4B", 20, SUB)
    label(pen, (1404, 25), f"MUJOCO     SEED {seed}     {(index+1)/FPS:.2f} s", 19, SUB, True, "rt")
    pen.line((36, 66, 1404, 66), fill="#344755")
    label(pen, (36, 86), "An extra lift" if seed == 2210 else "A regression on the opposite side", 32)
    label(pen, (36, 140), PROMPTS[seed], 21, FG)
    for j, row in enumerate(pair):
        x = 36+j*700
        rgb, values = samples[j][index]
        label(pen, (x, 197), METHODS[j], 22)
        verdict = "TASK PASS" if row["passed"] else "TASK MISS"
        color = ACCENT if row["passed"] else CORAL
        if phase == "done":
            label(pen, (x+SIZE[0], 199), verdict, 21, color, True, "rt")
        image.paste(rgb, (x, 231))
        for k, (z, fraction) in enumerate(values):
            digit = "index" if seed == 2210 else "middle"
            txt = f"{('LEFT', 'RIGHT')[k]}   {z*100:.1f} cm   {digit} {fraction*100:.0f}%"
            label(pen, (x+338*k, 635), txt, 17, (ACCENT, GOLD)[k], True)
        pen.rounded_rectangle((x, 670, x+668, 803), 12, fill=PANEL)
        ms = (index+1)*1000//FPS
        ends = {}
        for act in row["receipt"]["reports"]:
            ends[act["step"]] = max(ends.get(act["step"], 0), act["action"]["ms"])
        lines = row["generation"]["raw"].splitlines()
        require(len(lines) == len(ends), "Use one source line per action group")
        for n, line in enumerate(lines):
            active = sum(ends[i] for i in range(n)) < ms <= sum(ends[i] for i in range(n+1))
            ink = ACCENT if active and phase == "running" else FG
            size = 18 if len(line) < 56 else 16
            label(pen, (x+16, 686+n*28), line, size, ink, True)
        if phase == "done":
            label(pen, (x, 822), NOTES[seed][j], 22, color)
    label(pen, (36, 863), "Measured hand height and finger closure    /    Same instruction and initial state", 16, SUB)
    label(pen, (1404, 863), "BOTH MOTION RECEIPTS SUCCEEDED" if phase == "done" else "HUMANOIDBENCH   /   STAND",
          16, SUB, True, "rt")
    return image


def render(out):
    require(not out.exists(), "Choose a new output path")
    groups = [{r["view"]["seed"]: r["result"] for r in rows}
              for rows in (baseline(), read(ROOT/"round-2.jsonl.gz"))]
    writer = imageio_ffmpeg.write_frames(
        str(out), DIMS, fps=FPS, codec="libx264", quality=8, macro_block_size=1,
        output_params=["-threads", "3", "-movflags", "+faststart"])
    writer.send(None)
    try:
        for seed in PROMPTS:
            pair = [group[seed] for group in groups]
            require(pair[0]["passed"] != pair[1]["passed"] and all(r["motion_ok"] for r in pair),
                    "Expected a changed outcome with successful motions")
            frames = [record(seed, r) for r in pair]
            count = len(frames[0])
            require(count == len(frames[1]), "Duration changed")
            for idx, phase, repetitions in [(0, "reading", 38), *((i, "running", 1) for i in range(count)),
                                            (count-1, "done", 75)]:
                payload = draw(seed, pair, frames, idx, phase).tobytes()
                for _ in range(repetitions):
                    writer.send(payload)
            print(seed, count, "measured frames per guide", flush=True)
    finally:
        writer.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    render(parser.parse_args().out)
