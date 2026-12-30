"""Render an actual dropped box and a two-stroke recovery, with the original RUA programs."""

import argparse
import math
from pathlib import Path

import imageio_ffmpeg
import mujoco
from PIL import Image, ImageDraw

from benchmarks.render import ACCENT, BG, FG, FPS, SUB, camera, label, marker
from rcl.compact import COMPACT
from rcl.sim import Humanoid

from ..report import read, require
from ..rsi import read_json
from .evidence import ROOT
from .push_study import setup

DIM, SIZE = (1480, 944), (688, 430)
GOLD, RED, PANEL, MUTED = "#ffce84", "#ff9e8e", "#1b2b38", "#334954"
SEED = 9004
METHODS = ("typed", "nominal")


def render_scene(renderer, sim, view):
    renderer.update_scene(sim.u.data, camera=view)
    e = sim.episode
    for i in range(36):
        theta = 2*math.pi*i/36
        marker(renderer.scene, [e.goal[0]+.05*math.cos(theta), e.goal[1]+.05*math.sin(theta), .905],
               .006, [.01, .64, .34, 1.0])
    marker(renderer.scene, e.goal, .050, [.02, .74, .48, .65])
    marker(renderer.scene, sim.u.robot.left_hand_position(), .017, [.09, .40, 1., 1.])
    return Image.fromarray(renderer.render())


def replay(method, row, policy):
    samples = {}
    _, spec, _ = setup(method, "h1hand", policy)
    with Humanoid("push", "h1hand", SEED, sweep=spec) as sim:
        model = sim.u.model
        model.vis.global_.offwidth, model.vis.global_.offheight = SIZE
        model.vis.quality.shadowsize, model.vis.quality.offsamples = 1536, 2
        cam = camera(sim)
        cam.lookat[:] = [.63, 0., 1.06]
        cam.distance, cam.azimuth, cam.elevation = 2.24, 223, -36
        with mujoco.Renderer(model, SIZE[1], SIZE[0]) as renderer:
            def capture(h, plans):
                e = h.episode
                if e.ticks % 2 == 0 or e.done or e.ticks == 155:
                    image = render_scene(renderer, h, cam)
                    samples[e.ticks] = (image, e.distance, e.hand_contacts, e.dropped)
            capture(sim, [])
            sim.on_tick = capture
            for step, turn in enumerate(row["turns"]):
                raw = turn["generation"]["raw"]
                token = sim.observe()["snapshot"]
                require(sim.check(token, raw, syntax=COMPACT, preview=True) == turn["check"], "Changed source")
                if "receipt" in turn:
                    r = sim.run(f"rua-{step}", token, raw, syntax=COMPACT)
                    recorded = turn["receipt"]
                    require(dict(r, before=recorded["before"], after=recorded["after"]) == recorded,
                            "Physical replay diverged")
            require(sim.episode.summary() == row["outcome"], "Outcome changed")
    return samples


def decision(method, tick, phase):
    if method == "typed":
        if tick >= 220:
            return 4, "DROPPED", RED
        if tick >= 130:
            return 2, "IN MOTION", GOLD
        if tick >= 40:
            return 1, "IN MOTION", GOLD
        return 0, "FIRST BATCH", FG
    if phase == "review":
        return 0, "BATCH REJECTED", RED
    if phase == "observe":
        return 1, "OBSERVE AGAIN", GOLD
    if tick >= 299:
        return 2, "GOAL REACHED", ACCENT
    if tick >= 155:
        return 2, "SECOND STROKE", ACCENT
    return 1, "FIRST STROKE", ACCENT


def draw(rows, samples, tick, phase):
    frame = Image.new("RGB", DIM, BG)
    p = ImageDraw.Draw(frame)
    label(p, (38, 27), "RCL", 26, ACCENT, True)
    label(p, (124, 29), "HUMANOIDBENCH   /   PUSH    +    H1HAND", 20, SUB, True)
    label(p, (1442, 29), "RUA    /    Qwen3-VL-4B    /    Seed 9004", 20, SUB, True, "rt")
    p.line((38, 71, 1442, 71), fill=MUTED)
    label(p, (38, 93), "Push the box to the green target", 37)
    label(p, (1442, 106), "Matched reset    /    MuJoCo    /    50 Hz", 20, SUB, False, "rt")
    for j, name in enumerate(METHODS):
        x = 38+j*716
        row = rows[name]
        t = min(tick, row["outcome"]["ticks"])
        if t not in samples[name]:
            t -= 1
        image, dist, contacts, dropped = samples[name][t]
        idx, stage, color = decision(name, tick, phase)
        label(p, (x, 160), ("Point and move", "Geometric sweep")[j], 25)
        label(p, (x+SIZE[0], 164), stage, 20, color, True, "rt")
        frame.paste(image, (x, 201))
        label(p, (x, 650), f"Gap   {dist*100:5.1f} cm", 22, RED if dropped else ACCENT if dist < .05 else FG, True)
        label(p, (x+260, 652), f"Contact   {contacts*20:4} ms", 19, SUB, True)
        label(p, (x+SIZE[0], 652), f"{t*.02:.2f} s", 20, SUB, True, "rt")
        p.rounded_rectangle((x, 698, x+SIZE[0], 840), 12, fill=PANEL)
        turn = row["turns"][idx]
        raw = turn["generation"]["raw"]
        badge = f"RUA  /  batch {idx+1}"
        label(p, (x+16, 712), badge, 16, SUB, True)
        if "receipt" not in turn:
            label(p, (x+SIZE[0]-16, 712), turn["check"]["error"]["code"]+"   /   no motion", 16, RED, True, "rt")
        for i, line in enumerate(raw.splitlines()):
            label(p, (x+16, 742+30*i), line, 20, color if j else FG, True)
    if phase == "review":
        message = "A sweep must run alone. The first proposal on the right was rejected before motion."
    elif phase == "observe":
        message = "After one sweep the box is still 26.3 cm away. RUA sees a new image and requests another stroke."
    elif phase == "end":
        message = "The second stroke reaches 3.5 cm. The simulator ends the successful episode during motion."
    elif tick >= 220:
        message = "The box fell off the table on the left. Both later attempts failed preflight."
    else:
        message = "Blue marks the left hand. Gap measures the box center to the goal. Contact is sampled every 20 ms."
    label(p, (38, 866), message, 21)
    label(p, (38, 908), "ACTUAL MODEL OUTPUT    /    DEVELOPMENT REPLAY    /    Pauses added for reading", 16, SUB, True)
    return frame


def render(out, still=None):
    require(not out.exists(), "Choose a new MP4 file")
    rows = {entry["method"]: entry["record"] for entry in read(ROOT/"push-development.jsonl.gz")
            if entry["record"]["seed"] == SEED and entry["method"] in METHODS}
    frozen = read_json(ROOT/"push-policy.json")
    samples = {name: replay(name, row, frozen) for name, row in rows.items()}
    require(rows["nominal"]["outcome"]["passed"] and rows["typed"]["outcome"]["dropped"],
            "Expected a recovery and a drop")
    require(round(100*samples["nominal"][155][1], 1) == 26.3 and
            round(100*samples["nominal"][299][1], 1) == 3.5, "Caption does not match the measurements")
    writer = imageio_ffmpeg.write_frames(str(out), DIM, fps=FPS, codec="libx264", quality=8,
                                        macro_block_size=1, output_params=["-threads", "3", "-movflags", "+faststart"])
    writer.send(None)
    try:
        shots = [(0, "review", 64)] + [(i, "run", 1) for i in range(0, 155, 2)]
        shots += [(155, "observe", 66)] + [(i, "run", 1) for i in range(156, 299, 2)]
        shots += [(299, "end", 90)]
        for tick, phase, repetitions in shots:
            frame = draw(rows, samples, tick, phase)
            if phase == "observe" and still:
                frame.save(still)
            data = frame.tobytes()
            for _ in range(repetitions):
                writer.send(data)
    finally:
        writer.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--still", type=Path)
    args = parser.parse_args()
    render(args.out, args.still)
