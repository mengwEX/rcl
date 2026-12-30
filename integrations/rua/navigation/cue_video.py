"""Show exactly what the model saw before departure and how the three replies diverged."""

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
from ..contact.inference import rgb_digest
from ..report import read, require
from ..rsi import read_json
from . import cue, cue_study, junction, junction_trials
from .camera import COLORS, overhead
from .junction_video import COLUMNS, SIDE, SIZE
from .maze import pelvis
from .route_study import collect
from .video import LINE, PANEL, WARN, follow


def cases(seed):
    full = collect(read(ROOT/"delayed-development.jsonl.gz"))["h1hand"]["tagged"]
    params = read_json(ROOT/"delayed-policy.json")["settings"]["h1hand"]
    rows = [r for r in full if r["seed"] == seed]
    cue_study.examine({"tagged": rows}, "h1hand", [seed], params, {"tagged": "tagged"})
    require(all([t["tree"]["scene"]["tick"] for t in r["turns"]] == [0, 300, 600, 900] and
                all(t["result"]["status"] == "succeeded" for t in r["turns"])
                and r["outcome"]["ticks"] == 1000 for r in rows), "Expected four completed requests")
    require(all(len({r["turns"][i]["rgb"] for r in rows}) == n for i, n in enumerate((3, 1, 1)))
            and all(len({r["turns"][i]["generation"]["raw"] for r in rows}) == n
                    for i, n in enumerate((1, 1, 3, 1)))
            and all(r["outcome"]["samples"][:12] == rows[0]["outcome"]["samples"][:12] for r in rows),
            "Expected different initial colors, common prefix and different fork decisions")
    return rows, params


def initial(row):
    items = row["turns"][0]["tree"]["scene"]["objects"]
    (point, color), = [(k, c) for k, v in items.items() for c in v.get("tags", ())]
    return point, color


def heading(rows, t):
    canvas = Image.new("RGB", SIZE, BG)
    d = ImageDraw.Draw(canvas)
    label(d, (24, 19), "RCL", 26, ACCENT, True)
    label(d, (112, 22), "LAMP MEMORY   /   H1Hand", 21, SUB, True)
    label(d, (1512, 22), f'RUA   /   Qwen3-VL-4B    /    Seed {rows[0]["seed"]}', 20, SUB, True, "rt")
    d.line((24, 60, 1512, 60), fill=LINE)
    title = ("Remember the first color" if t == 0 else "The lamp goes dark" if t < junction.CHANGE
             else "Same view, three choices" if t < 900 else "Hold at the selected exit")
    label(d, (24, 81), title, 34)
    if t == 0:
        text = "Three views at departure"
    elif 600 <= t < 900:
        text = "Only the past color differs"
    else:
        text = rows[0]["turns"][min(3, t//300)]["generation"]["raw"].strip()
    label(d, (590, 86), text, 25, ACCENT, True)
    label(d, (1512, 88), f"{t*.02:5.2f} / 20.00 s", 22, SUB, True, "rt")
    d.rectangle((24, 141, 1512, 145), fill=LINE)
    d.rectangle((24, 141, 24+round(t*1.488), 145), fill=ACCENT)
    return canvas, d


def legend(d, row, x, y):
    point, color = initial(row)
    label(d, (x, y), "Run "+"ABC"[row["variant"]], 23, FG)
    d.ellipse((x+213, y+2, x+234, y+23), fill=COLORS[color])
    label(d, (x+480, y+2), f"First at {point}   {color.upper():>5}", 21, FG, True, "rt")


def opening(env, rows, params):
    canvas, d = heading(rows, 0)
    for x, row in zip(COLUMNS, rows):
        legend(d, row, x, 180)
        args = (env, row["robot"], row["seed"], row["variant"], params, row["method"], True)
        with junction_trials.open_session(*args) as (host, reader, _):
            host.observe()
            require(rgb_digest(reader.png) == row["turns"][0]["rgb"], "First frame changed")
            with Image.open(io.BytesIO(reader.png)) as shot:
                canvas.paste(shot, (x, 236))
        raw = row["turns"][0]["generation"]["raw"].strip()
        label(d, (x, 757), raw, 26, ACCENT, True)
    d.line((24, 844, 1512, 844), fill=LINE)
    label(d, (24, 884), "Follow the same two waypoints. At the junction, choose the exit matching the first lamp.", 25, FG)
    label(d, (24, 946), "The three initial camera frames above are the inputs to RUA. Each run has its own observation history.", 21, SUB)
    return canvas


def prefix(rows, t, top, side):
    canvas, d = heading(rows, t)
    label(d, (24, 175), "Shared path   /   3 runs", 22, FG)
    label(d, (528, 175), "Tracking view   /   Simulated motion at 50 Hz", 22, SUB)
    canvas.paste(top, (24, 220))
    canvas.paste(side, (528, 220))
    label(d, (24, 726), "Overhead camera and measured path", 20, SUB)
    for x, r in zip(COLUMNS, rows):
        legend(d, r, x, 818)
        d.rounded_rectangle((x, 870, x+480, 932), radius=10, fill=PANEL)
        label(d, (x+18, 890), "Current lamps   /   all dark", 21, SUB, True)
    label(d, (24, 969), "The exit lights will turn on at 12 seconds.", 20, SUB)
    return canvas


def ending(rows, t, folder):
    canvas, d = heading(rows, t)
    for x, row in zip(COLUMNS, rows):
        legend(d, row, x, 168)
        with Image.open(folder/f'{row["variant"]}-{t}.png') as shot:
            canvas.paste(shot, (x, 210))
        turn = row["turns"][2]
        label(d, (x, 710), turn["generation"]["raw"].strip(), 22, ACCENT, True)
        target = turn["result"]["legs"][0]["source"]
        label(d, (x+480, 712), target, 18, SUB, True, "rt")
        if t == 1000:
            ok = row["score"]["strict"]
            label(d, (x, 970), "Strict pass" if ok else "Strict failure", 20, ACCENT if ok else WARN)
            label(d, (x+480, 970), f'{row["outcome"]["wall_ticks"]} wall ticks', 19, SUB, True, "rt")
    return canvas


def render(rows, params, output, still=None):
    require(not output.exists(), "Use a new output")
    partial = output.with_suffix(".partial.mp4")
    with tempfile.TemporaryDirectory() as tmp, maze_environment(rows[0]["robot"]) as env:
        folder = Path(tmp)
        for row in rows:
            junction_trials.replay(env, row, params, pixels=True)
        lead = opening(env, rows, params).tobytes()
        writer = imageio_ffmpeg.write_frames(str(partial), SIZE, fps=FPS, quality=8, codec="libx264",
                                             macro_block_size=1, output_params=["-threads", "3", "-movflags", "+faststart"])
        writer.send(None)
        try:
            for _ in range(3*FPS):
                writer.send(lead)
            u = env.unwrapped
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
                            lights = cue.lights(row["seed"], row["variant"], t)
                            side = follow(renderer, record, view, points, lights)
                            with Image.open(io.BytesIO(top(points, lights, trail=path))) as above:
                                if t < junction.CHANGE:
                                    writer.send(prefix(rows, t, above, side).tobytes())
                                else:
                                    shot = Image.new("RGB", (480, 742), BG)
                                    shot.paste(above)
                                    shot.paste(side.resize((480, 270), Image.Resampling.LANCZOS).crop((0, 36, 480, 238)),
                                               (0, 540))
                                    shot.save(folder/f'{row["variant"]}-{t}.png', compress_level=1)
                        junction_trials.replay(env, row, params, pixels=False, frames=capture)
            for t in range(600, 1001, 2):
                frame = ending(rows, t, folder)
                if still and t == 790:
                    frame.save(still)
                data = frame.tobytes()
                for _ in range(51 if t == 600 or t == 1000 else 1):
                    writer.send(data)
        finally:
            writer.close()
    partial.rename(output)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, default=35400)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--still", type=Path)
    args = p.parse_args()
    render(*cases(args.seed), args.output, args.still)


if __name__ == "__main__":
    main()
