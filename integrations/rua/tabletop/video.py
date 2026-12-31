"""Render an audited operator trial. The inset freezes the exact image for the current decision."""

import argparse
import io
import textwrap
from contextlib import contextmanager
from pathlib import Path

import imageio_ffmpeg
import mujoco as mj
import numpy as np
from PIL import Image, ImageDraw

from benchmarks.render import ACCENT, BG, FG, FPS, SUB, label

from ..contact.inference import rgb_digest
from ..report import read, require
from . import evidence, tasks, transfers
from .calibration import ROOT
from .camera import camera
from .world import World

SIZE, SIDE, INSET = (1440, 864), 672, 336
PANEL, LINE, WARN = "#1d2d3b", "#364b57", "#ffb39a"
COLORS = {"red": "#ff747a", "blue": "#719aff"}
TITLES = {"match": "Match each cube to its pad", "stack": "Stack both cubes on the base",
          "swap": "Swap the cubes via the spare pad"}


@contextmanager
def presentation(world, *, azimuth=138, elevation=-29):
    """Viewer-only angle with a studio floor and no controller handles. The RUA camera stays unchanged."""
    model = world.model
    v = model.vis.global_
    old = v.offwidth, v.offheight, model.vis.quality.offsamples
    try:
        v.offwidth = v.offheight = SIDE
        model.vis.quality.offsamples = 4
        with mj.Renderer(model, SIDE, SIDE) as renderer:
            cam = mj.MjvCamera()
            mj.mjv_defaultCamera(cam)
            cam.lookat[:] = [1.305, .75, .455]
            cam.distance, cam.azimuth, cam.elevation = .81, azimuth, elevation
            floor = model.geom("floor0").id
            handle = model.body("robot0:mocap").id

            def photo():
                renderer.update_scene(world.data, camera=cam)
                renderer.scene.flags[mj.mjtRndFlag.mjRND_SKYBOX] = 0
                for g in renderer.scene.geoms[:renderer.scene.ngeom]:
                    if g.objtype != mj.mjtObj.mjOBJ_GEOM or g.objid < 0:
                        continue
                    if model.geom_bodyid[g.objid] == handle:
                        g.rgba[3] = 0.
                    if g.objid in (world.table, floor):
                        g.texid = g.matid = -1
                        g.rgba[:] = [.56, .61, .63, 1] if g.objid == world.table else [.10, .18, .24, 1]
                        g.specular = .1
                    if g.objid in world.cubes.values():
                        g.rgba[1] += .08
                geom = renderer.scene.geoms[renderer.scene.ngeom]
                mj.mjv_initGeom(geom, mj.mjtGeom.mjGEOM_BOX, np.array([9., 9., .01]),
                                np.array([0., 0., -.021]), np.eye(3).ravel(),
                                np.array([.10, .18, .24, 1.], dtype=np.float32))
                renderer.scene.ngeom += 1
                return Image.fromarray(renderer.render())
            yield photo
    finally:
        v.offwidth, v.offheight, model.vis.quality.offsamples = old


def program(draw, row, idx, tick):
    """Display exact operator text, including failed attempts, beside the observation."""
    turns = row["turns"]
    cards, space = [], 265
    for k in range(idx, -1, -1):
        turn = turns[k]
        raw = turn["generation"]["raw"].strip()
        lines = [line for source in raw.splitlines() for line in textwrap.wrap(
            source, 28, replace_whitespace=False, drop_whitespace=False)]
        if "selected" in turn.get("result", {}) and turn["result"]["bound"] != raw:
            lines.append("= "+turn["result"]["bound"])
        height = 28+len(lines)*20
        if height > space:
            break
        response = turn["result"] if "result" in turn else turn.get("receipt", turn.get("check"))
        error = (response.get("error") or {}).get("code")
        color = ACCENT if k == idx else SUB
        status = "OK"
        if response["status"] == "previewed":
            status = "Draft"
        elif k == idx and tick < row["trace"]["used"]:
            status = "Running"
        elif error:
            color, status = WARN, error
        started = turn["tree"]["scene"]["tick"]*tasks.TICK/1000
        cards.append((k, started, color, status, lines))
        space -= height
    require(cards, "Choose a shorter program for this replay")
    y = 207
    for k, start, color, status, lines in reversed(cards):
        label(draw, (1112, y), f"{k+1:02d}   {start:.2f}s", 14, SUB, True)
        label(draw, (1388, y), status, 14, color, True, "rt")
        y += 18
        for line in lines:
            label(draw, (1112, y), line, 16, color, True)
            y += 20
        y += 10


def compose(row, spec, tick, observation, image, idx, state):
    frame = Image.new("RGB", SIZE, BG)
    draw = ImageDraw.Draw(frame)
    final = tick == tasks.HORIZON
    label(draw, (32, 23), "RCL", 27, ACCENT, True)
    label(draw, (117, 28), "TWO-CUBE TASKS   /   MuJoCo", 19, SUB, True)
    label(draw, (1408, 28), f'RUA   /   Qwen3-VL-4B   /   Seed {row["seed"]}', 19, SUB, True, "rt")
    draw.line((32, 67, 1408, 67), fill=LINE)
    label(draw, (32, 88), TITLES[row["task"]], 32)
    label(draw, (736, 94), "Start with the", 23, SUB)
    tint = spec["color"]
    draw.ellipse((911, 96, 932, 117), fill=COLORS[tint])
    label(draw, (943, 94), tint+" cube", 23)
    label(draw, (1408, 94), f"{tick*.04:.2f} / 8.40 s", 23, SUB, True, "rt")

    frame.paste(image, (32, 144))
    frame.paste(observation, (736, 144))
    draw.rectangle((32, 813, 703, 816), fill=LINE)
    draw.rectangle((32, 813, 32+round(671*tick/tasks.HORIZON), 816), fill=ACCENT)
    draw.rounded_rectangle((1092, 144, 1408, 480), radius=12, fill=PANEL)
    label(draw, (1112, 163), "RUA program", 21, FG)
    program(draw, row, idx, tick)
    label(draw, (736, 501), "RUA input at decision "+str(idx+1), 18, SUB)
    mode = "Holding final command" if tick > row["trace"]["used"] else "Simulating"
    if final:
        mode = "Strict pass" if row["outcome"]["strict"] else "Strict failure"
    color = (ACCENT if row["outcome"]["strict"] else WARN) if final else SUB
    label(draw, (1408, 501), mode, 18, color, False, "rt")
    draw.line((736, 542, 1408, 542), fill=LINE)

    label(draw, (736, 565), "Measured at the current step", 21)
    label(draw, (1408, 565), f'Jaw gap   {state["gap"]*1000:.1f} mm', 18, SUB, True, "rt")
    for j, k in enumerate(tasks.CUBES):
        x = 736+j*344
        draw.rounded_rectangle((x, 611, x+328, 762), radius=12, fill=PANEL)
        draw.ellipse((x+20, 633, x+38, 651), fill=COLORS[spec["palette"][k]])
        label(draw, (x+51, 631), "Cube "+k, 19)
        height = (state["objects"][k][2]-tasks.Z)*1000
        label(draw, (x+308, 632), f"{height:+.1f} mm", 18, FG, True, "rt")
        label(draw, (x+20, 675), "Finger contact", 18, SUB)
        for n, touching in enumerate(state["touch"][k]):
            x0 = x+251+33*n
            draw.rounded_rectangle((x0, 675, x0+23, 692), radius=4, fill=ACCENT if touching else LINE)
        label(draw, (x+20, 716), "On table", 18, SUB)
        label(draw, (x+308, 716), "Yes" if state["table"][k] else "No", 18, FG, False, "rt")
    label(draw, (736, 791), "Height relative to start    /    Both lights = bilateral contact", 17, SUB)
    label(draw, (32, 836), "REPLAY    /    Presentation camera at 25 Hz    /    RUA input shown at each decision", 15, SUB, True)
    return frame


def render(row, out, still=None):
    require(not out.exists(), "Choose a new video filename")
    require(row["color"], "Use a regular color trial")
    for t in row["turns"]:
        raw = t["generation"]["raw"].strip()
        require(0 < len(raw) <= 200 and raw.isascii(), "Choose a readable trial")
    world = World()
    spec = tasks.layout(row["task"], row["seed"])
    tmp = out.with_suffix(".partial.mp4")
    writer = imageio_ffmpeg.write_frames(str(tmp), SIZE, fps=FPS, quality=8, codec="libx264",
        macro_block_size=1, output_params=["-threads", "3", "-movflags", "+faststart"])
    writer.send(None)
    idx, tick, observation = -1, 0, None
    try:
        with camera(world) as view, presentation(world) as side:
            def observe(*, color, projections=None):
                nonlocal idx, observation
                if projections is not None:
                    return view(color=color, projections=projections)
                idx += 1
                data = view(color=color)
                require(rgb_digest(data) == row["turns"][idx]["rgb"], "Changed camera input")
                observation = Image.open(io.BytesIO(data)).resize((INSET, INSET), Image.Resampling.LANCZOS)
                return data

            def capture(w, state):
                nonlocal tick
                tick += 1
                image = compose(row, spec, tick, observation, side(), idx, state)
                if tick == 88 and still:
                    image.save(still)
                for _ in range(51 if tick == tasks.HORIZON else 1):
                    writer.send(image.tobytes())

            audit = transfers.audit if "guide" in row else evidence.audit
            audit(row, row["task"], row["seed"], row["guide"] if "guide" in row else row["edits"], True,
                  world=world, render=observe, frames=capture)
            require(tick == tasks.HORIZON and idx+1 == len(row["turns"]), "Incomplete video")
    finally:
        writer.close()
    tmp.rename(out)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--method", default="menu")
    p.add_argument("--study", default="table", choices=("table", "workbench", "transfer", "script",
                                                        "references", "drafts", "access", "selection"))
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--still", type=Path)
    args = p.parse_args()
    archive = args.study+("-development" if 12800 <= args.seed < 12896 else "")
    row = next(v["row"] for v in read(ROOT/(archive+".jsonl.gz"))
               if v["method"] == args.method and v["row"]["seed"] == args.seed)
    render(row, args.output, args.still)


if __name__ == "__main__":
    main()
