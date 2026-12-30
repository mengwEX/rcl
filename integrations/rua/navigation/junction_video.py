"""Replay a recorded triplet with a shared start, then show the three physical continuations."""

import argparse
import io
import tempfile
from pathlib import Path

import imageio_ffmpeg
import mujoco as mj
from PIL import Image, ImageDraw

from benchmarks.render import ACCENT, BG, FG, FPS, SUB, label
from rcl.sim.backend import maze_environment

from ..contact.evidence import ROOT
from ..report import read, require
from ..rsi import read_json
from . import junction, junction_study, junction_trials
from .camera import COLORS, overhead
from .maze import pelvis
from .video import LINE, PANEL, WARN, follow

SIZE, SIDE = (1536, 1024), (984, 554)
COLUMNS = (24, 528, 1032)


def check(rows):
    require([r["variant"] for r in rows] == [0, 1, 2] and
            all(len({r[k] for r in rows}) == 1 for k in ("seed", "robot", "instruction", "method")),
            "Choose three continuations of the same reset and guide")
    require(all(r["color"] and r["outcome"]["ticks"] == 1000 and len(r["turns"]) == 2 and
                all(t["result"]["status"] == "succeeded" for t in r["turns"]) for r in rows),
            "Choose three complete two-turn trials")
    plans = [r["turns"][0] for r in rows]
    require(len({t["rgb"] for t in plans}) == len({t["generation"]["raw"] for t in plans}) == 1 and
            all(len(t["result"]["legs"]) == 3 and t["generation"]["raw"].strip().startswith("body.visit(")
                for t in plans), "Choose one shared program with three visits")
    require(len({tuple(x["source"] for x in t["result"]["legs"][:2]) for t in plans}) == 1 and
            len({t["result"]["legs"][2]["source"] for t in plans}) == 3 and
            all(r["turns"][1]["generation"]["raw"].strip() == "wait_ms(2000)" for r in rows),
            "Expected three different final destinations and a measured hold")
    require(all(r["outcome"]["samples"][:12] == rows[0]["outcome"]["samples"][:12] for r in rows),
            "Divergent physical histories before the light change")


def heading(row, tick, *, fixture=False):
    canvas = Image.new("RGB", SIZE, BG)
    d = ImageDraw.Draw(canvas)
    label(d, (24, 19), "RCL", 26, ACCENT, True)
    label(d, (112, 22), "JUNCTION   /   H1Hand" if row["robot"] == "h1hand" else "JUNCTION   /   H1", 21, SUB, True)
    source = "MECHANICAL TEST ONLY" if fixture else "RUA   /   Qwen3-VL-4B"
    label(d, (1512, 22), f'{source}    /    Seed {row["seed"]}', 20, SUB, True, "rt")
    d.line((24, 60, 1512, 60), fill=LINE)
    label(d, (24, 81), "Follow the colors in order" if tick < 600 else "Same program, three exits", 34)
    code = row["turns"][int(tick >= 900)]["generation"]["raw"].strip()
    label(d, (567, 86), code, min(27, 1100//max(1, len(code))), ACCENT, True)
    label(d, (1512, 88), f"{tick*.02:5.2f} / 20.00 s", 22, SUB, True, "rt")
    d.rectangle((24, 141, 1512, 145), fill=LINE)
    d.rectangle((24, 141, 24+round(tick*1.488), 145), fill=ACCENT)
    return canvas, d


def first(row, tick, top, side, fixture):
    canvas, d = heading(row, tick, fixture=fixture)
    label(d, (24, 175), "Shared start   /   3 identical resets", 22, FG)
    label(d, (528, 175), "Tracking view   /   Simulated motion at 50 Hz", 22, SUB)
    canvas.paste(top, (24, 220))
    canvas.paste(side, (528, 220))
    label(d, (24, 728), "Overhead camera with measured path", 19, SUB)
    for i, (x, leg) in enumerate(zip(COLUMNS, row["turns"][0]["result"]["legs"])):
        selected = i == tick//300
        color = leg["selector"][1:]
        d.rounded_rectangle((x, 811, x+480, 941), radius=12, fill=PANEL)
        d.ellipse((x+20, 836, x+47, 863), fill=COLORS[color])
        label(d, (x+60, 837), leg["selector"], 23, FG, True)
        label(d, (x+455, 839), f"{i*6:02d}–{(i+1)*6:02d} s", 19, SUB, True, "rt")
        value = leg["source"] if i <= tick//300 else "Resolved at departure"
        label(d, (x+20, 888), value, 24, ACCENT if selected else SUB, True)
    label(d, (24, 975), "The signs can change at 12 s. Each leg uses the latest measured color.", 20, SUB)
    return canvas


def branch(row, top, side):
    picture = Image.new("RGB", (480, 815), BG)
    p = ImageDraw.Draw(picture)
    variant = row["variant"]
    name = ("Unchanged", "Redirect 1", "Redirect 2")[variant]
    label(p, (0, 3), name, 23, FG)
    leg = row["turns"][0]["result"]["legs"][2]
    p.ellipse((215, 5, 237, 27), fill=COLORS[leg["selector"][1:]])
    label(p, (480, 5), leg["source"], 22, ACCENT, True, "rt")
    picture.paste(top, (0, 44))
    picture.paste(side.resize((480, 270), Image.Resampling.LANCZOS), (0, 534))
    return picture


def final(rows, tick, directory, fixture):
    canvas, p = heading(rows[0], tick, fixture=fixture)
    for r, x in zip(rows, COLUMNS):
        with Image.open(directory/f'{r["variant"]}-{tick}.png') as shot:
            canvas.paste(shot, (x, 163))
        if tick < 900:
            status, color = "Following the current sign", SUB
        elif tick < 1000:
            status, color = "Holding at the last target", SUB
        else:
            passed = r["score"]["strict"]
            status, color = ("Strict pass", ACCENT) if passed else ("Strict failure", WARN)
            status += f'   /   {r["outcome"]["wall_ticks"]} wall ticks'
        label(p, (x, 979), status, 18, color)
    return canvas


def render(rows, params, output, still=None, *, fixture=False):
    check(rows)
    require(not output.exists(), "Choose a new output")
    partial = output.with_suffix(".partial.mp4")
    with tempfile.TemporaryDirectory() as tmp, maze_environment(rows[0]["robot"]) as env:
        directory = Path(tmp)
        for row in rows:
            junction_trials.replay(env, row, params, pixels=True)
        writer = imageio_ffmpeg.write_frames(str(partial), SIZE, fps=FPS, quality=8, codec="libx264",
                                             macro_block_size=1, output_params=["-threads", "3", "-movflags", "+faststart"])
        writer.send(None)
        u = env.unwrapped
        try:
            with overhead(u) as top:
                u.model.vis.global_.offwidth, u.model.vis.global_.offheight = SIDE
                with mj.Renderer(u.model, SIDE[1], SIDE[0]) as renderer:
                    for row in rows:
                        points = {k: v["position_m"] for k, v in row["end"]["scene"]["objects"].items()}
                        path, view = [], mj.MjvCamera()
                        mj.mjv_defaultCamera(view)
                        view.azimuth, view.elevation, view.distance = 143, -34, 3.84
                        def capture(record):
                            t = record.ticks
                            if t % 2:
                                return
                            xy = pelvis(u)[:2]
                            path.append(xy.tolist())
                            if t == 2:
                                view.lookat[:] = [*xy, .86]
                            else:
                                view.lookat[:2] += .28*(xy-view.lookat[:2])
                            if t < junction.CHANGE and row["variant"]:
                                return
                            palette = junction.lights(row["seed"], row["variant"], t)
                            side = follow(renderer, record, view, points, palette)
                            with Image.open(io.BytesIO(top(points, palette, trail=path))) as above:
                                if t >= junction.CHANGE:
                                    image = branch(row, above, side)
                                    image.save(directory/f'{row["variant"]}-{t}.png', compress_level=1)
                                else:
                                    writer.send(first(row, t, above, side, fixture).tobytes())
                        junction_trials.replay(env, row, params, pixels=False, frames=capture)
            for t in range(600, 1001, 2):
                image = final(rows, t, directory, fixture)
                if still and t == 800:
                    image.save(still)
                for _ in range(26 if t == 600 else 51 if t == 1000 else 1):
                    writer.send(image.tobytes())
        finally:
            writer.close()
    partial.rename(output)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--study", choices=("junction", "selectors"), default="selectors")
    p.add_argument("--method", default="steer")
    p.add_argument("--robot", default="h1hand")
    p.add_argument("--seed", required=True, type=int)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--still", type=Path)
    args = p.parse_args()
    policy = read_json(ROOT/(args.study+"-policy.json"))
    params = junction_study.profile(policy, args.robot, args.method)
    name = args.study+("-development" if args.seed in junction_study.DEV else "")
    rows = [item["row"] for item in read(ROOT/(name+".jsonl.gz"))
            if item["row"]["seed"] == args.seed and item["row"]["robot"] == args.robot
            and item["condition"] == args.method]
    render(rows, params, args.output, args.still)


if __name__ == "__main__":
    main()
