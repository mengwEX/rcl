"""Render the exact RUA action stream with the registered camera and a tracking view."""

import argparse
import io
import math
from pathlib import Path

import imageio_ffmpeg
import mujoco as mj
import numpy as np
from PIL import Image, ImageColor, ImageDraw

from benchmarks.render import ACCENT, BG, FG, FPS, SUB, label
from rcl.sim.backend import maze_environment

from ..contact.evidence import ROOT
from ..report import read, require
from ..rsi import read_json
from . import deadline, route_evidence, route_study, study, trials
from .calibration import strict
from .camera import COLORS, overhead
from .maze import pelvis

DIM, VIEW = (1440, 848), (856, 480)
PANEL, LINE, WARN = "#1b2b38", "#334954", "#ffb39a"


def follow(renderer, record, camera, points, palette):
    """Change wall shading and add colored ground rings only in the presentation camera."""
    renderer.update_scene(record.u.data, camera=camera)
    m = record.u.model
    wall = m.body("maze").id
    scene = renderer.scene
    for g in scene.geoms[:scene.ngeom]:
        if g.objtype != mj.mjtObj.mjOBJ_GEOM or g.objid < 0:
            continue
        if m.geom_bodyid[g.objid] == wall:
            g.size[:2] *= 0.995
            # Avoid intersecting the floor in the translucent tracking view.
            g.size[2] -= 0.005
            g.pos[2] += 0.005
            g.rgba[:] = [0.17, 0.30, 0.38, 0.26]
        if m.geom(g.objid).name.startswith("intersection_"):
            g.rgba[3] = 0.
    for name, point in points.items():
        color = np.array([*ImageColor.getrgb(COLORS[palette[name]]), 255])/255.
        for i in range(40):
            a = i*math.pi/20
            at = [point[0]+.4*math.cos(a), point[1]+.4*math.sin(a), .013]
            geom = scene.geoms[scene.ngeom]
            mj.mjv_initGeom(geom, mj.mjtGeom.mjGEOM_SPHERE, np.full(3, .025), at, np.eye(3).ravel(), color)
            scene.ngeom += 1
    return Image.fromarray(renderer.render())


def draw(row, ids, palette, status, overview, side, turn):
    frame = Image.new("RGB", DIM, BG)
    p = ImageDraw.Draw(frame)
    tick, stage, held, walls, xy, total = status
    label(p, (36, 24), "RCL", 26, ACCENT, True)
    label(p, (125, 27), "HUMANOIDBENCH   /   MAZE    +    "+row["robot"].upper(), 20, SUB, True)
    label(p, (1404, 27), f'RUA   /   Qwen3-VL-4B    /    Seed {row["seed"]}', 20, SUB, True, "rt")
    p.line((36, 68, 1404, 68), fill=LINE)
    label(p, (36, 89), "Visit the markers in order", 33)
    for i, name in enumerate(ids):
        x = 522+i*177
        color = palette[name]
        p.ellipse((x, 96, x+22, 118), fill=COLORS[color])
        label(p, (x+34, 94), color.title(), 24, FG if stage <= i+1 else ACCENT)
        if i < 2:
            label(p, (x+130, 94), ">", 22, SUB, True)
    label(p, (1404, 95), f"{tick*.02:5.2f} / 20.00 s", 22, SUB, True, "rt")
    frame.paste(overview, (36, 147))
    frame.paste(side, (548, 147))
    p.rectangle((36, 627, 1404, 630), fill=LINE)
    p.rectangle((36, 627, 36+round(tick*1.368), 630), fill=ACCENT)
    label(p, (36, 652), "RUA   /   registered camera", 19, SUB, True)
    label(p, (548, 652), "Tracking view   /   40 cm rings", 19, SUB, True)
    label(p, (1404, 651), f"Base   {xy[0]:.2f}, {xy[1]:.2f} m", 20, SUB, True, "rt")
    p.rounded_rectangle((36, 694, 516, 794), radius=11, fill=PANEL)
    idx = row["turns"].index(turn)+1
    label(p, (52, 710), f"RUA   /   turn {idx}", 17, SUB, True)
    if "result" in turn and turn["result"].get("preview"):
        leg = next(g for g in turn["result"]["legs"] if g["after"]["scene"]["tick"] >= tick)
        label(p, (500, 710), leg["source"], 17, SUB, True, "rt")
    raw = turn["generation"]["raw"].strip().replace("\n", "   ")
    label(p, (52, 749), raw, min(25, int(720/max(1, len(raw)))), ACCENT, True)
    fields = [("Markers", f"{max(0, stage-1)} / 3"), ("Wall ticks", str(walls)),
              ("At finish", f"{held*.02:.2f} s"), ("Return", f"{total:.1f}")]
    for i, (key, value) in enumerate(fields):
        x = 548+222*i
        p.rounded_rectangle((x, 694, x+190, 794), radius=11, fill=PANEL)
        label(p, (x+14, 710), key, 18, SUB)
        color = WARN if i == 1 and walls else ACCENT if i == 2 and held >= 50 else FG
        label(p, (x+14, 748), value, 24, color, True)
    label(p, (36, 813), "ACTUAL MODEL OUTPUT    /    MuJoCo at 50 Hz    /    Display at 25 fps    /    Hold at end", 16, SUB, True)
    return frame


def render(row, params, edits, out, still=None):
    require(strict(row["outcome"]), "Select a complete, contact-free success")
    require(not out.exists(), "Choose a new output")
    ids, palette, _ = trials.registration(row["seed"])
    points = {k: v["position_m"] for k, v in row["end"]["scene"]["objects"].items()}
    calls = [t for t in row["turns"] if "receipt" in t or t.get("result", {}).get("status") == "succeeded"]
    require(len(calls) == len(row["turns"]) and all(
        len(t["generation"]["raw"].strip()) <= 44 for t in calls), "Choose a readable episode")
    with maze_environment(row["robot"]) as env:
        # Rendering never changes physics. Check the precise inputs and RGB separately first.
        def replay(**options):
            if "routes" in row:
                require(row["color"], "Choose a trial with visible colors")
                route_evidence.audit(row, row["robot"], row["seed"], params, row["routes"], edits,
                                     True, env=env, **options)
            else:
                study.audit_row(row, row["robot"], row["method"], params, edits, env, **options)
        replay(pixels=True)
        tmp = out.with_suffix(".partial.mp4")
        writer = imageio_ffmpeg.write_frames(str(tmp), DIM, fps=FPS, quality=8, codec="libx264",
            macro_block_size=1, output_params=["-threads", "3", "-movflags", "+faststart"])
        writer.send(None)
        u = env.unwrapped
        view = mj.MjvCamera()
        mj.mjv_defaultCamera(view)
        view.azimuth, view.elevation, view.distance = 143, -34, 3.84
        try:
            with overhead(u) as top:
                u.model.vis.global_.offwidth, u.model.vis.global_.offheight = VIEW
                with mj.Renderer(u.model, VIEW[1], VIEW[0]) as renderer:
                    def capture(record):
                        if record.ticks % 2:
                            return
                        xy = pelvis(u)[:2]
                        if record.ticks == 2:
                            view.lookat[:] = [*xy, .86]
                        else:
                            view.lookat[:2] += .28*(xy-view.lookat[:2])
                        turn = next(t for t in reversed(calls) if t["tree"]["scene"]["tick"] < record.ticks)
                        left = Image.open(io.BytesIO(top(points, palette)))
                        right = follow(renderer, record, view, points, palette)
                        status = (record.ticks, record.stage, record.held, record.collisions, xy, record.total)
                        image = draw(row, ids, palette, status, left, right, turn)
                        if record.ticks == 480 and still:
                            image.save(still)
                        for _ in range(51 if record.ticks == 1000 else 1):
                            writer.send(image.tobytes())
                    replay(frames=capture)
        finally:
            writer.close()
        tmp.rename(out)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", required=True, type=int)
    p.add_argument("--robot", default="h1hand")
    p.add_argument("--method", default="travel")
    p.add_argument("--route", action="store_true", help="Use the client route study")
    p.add_argument("--hold", action="store_true", help="Use the explicit deadline study")
    p.add_argument("--refresh", action="store_true", help="Use the capability refresh study")
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--still", type=Path)
    args = p.parse_args()
    if args.route or args.hold or args.refresh:
        prefix = "finish" if args.refresh else "hold" if args.hold else "route"
        frozen = read_json(ROOT/(prefix+"-policy.json"))
        params = frozen["params"][args.robot]
        if args.hold or args.refresh:
            _, edits, _ = deadline.options(args.method, frozen["methods"])
        else:
            _, edits, _ = route_study.config(args.method, frozen["rules"])
        name = prefix+"-development" if args.seed in study.improve.DEV else prefix
        row = next(item["row"] for item in read(ROOT/(name+".jsonl.gz")) if
                   (item["row"]["seed"], item["row"]["robot"], item["condition"]) ==
                   (args.seed, args.robot, args.method))
        render(row, params, edits, args.output, args.still)
        return
    frozen = read_json(ROOT/"maze-policy.json")
    params = study.profile(frozen["calibration"], args.method, args.robot)
    edits = study.settings(frozen["rules"], args.method)
    name = "maze-development" if args.seed in study.improve.DEV else "maze"
    row = next(r for r in read(ROOT/(name+".jsonl.gz")) if
               (r["seed"], r["robot"], r["method"]) == (args.seed, args.robot, args.method))
    render(row, params, edits, args.output, args.still)


if __name__ == "__main__":
    main()
