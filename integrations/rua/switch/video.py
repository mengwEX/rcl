"""Replay both observed panel continuations. The model never sees the display annotations."""

import argparse
import tempfile
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw

from benchmarks.render import ACCENT, BG, FG, FPS, SUB, label
from rcl.sim.backend import door_environment

from ..contact.evidence import ROOT
from ..navigation.camera import COLORS
from ..navigation.video import LINE, PANEL, WARN
from ..report import read, require
from ..rsi import read_json
from . import panel, trials
from .camera import camera
from .signals import TICK, windows

SIZE = (1296, 1008)
X = (32, 664)
SIDE = 600


def cases(seed, study, guide):
    active = read_json(ROOT/f"{study}-policy.json")["active"]
    rows = [r for group in read(ROOT/f"{study}-development.jsonl.gz") if group["name"] == guide
            for r in group["rows"] if r["seed"] == seed]
    require([r["branch"] for r in rows] == [0, 1] and
            all(r["robot"] == "h1hand" and r["vision"] == "live" and r["trace"]["ticks"] == 1000 and
                len(r["turns"]) == 3 and len(r["outcome"]["measured_ms"]) == 4 for r in rows),
            "Expected a completed two-panel pair")
    require(len({r["turns"][0]["rgb"] for r in rows}) == 1 and
            len({r["turns"][0]["generation"]["raw"] for r in rows}) == 1 and
            len({r["turns"][1]["rgb"] for r in rows}) == 2 and
            len({r["turns"][1]["generation"]["raw"] for r in rows}) == 2 and
            rows[0]["trace"]["lever_rad"][:300] == rows[1]["trace"]["lever_rad"][:300],
            "Choose a common first action and different second responses")
    return rows, active


def compose(rows, tick, folder):
    image = Image.new("RGB", SIZE, BG)
    d = ImageDraw.Draw(image)
    label(d, (32, 22), "RCL", 26, ACCENT, True)
    label(d, (112, 25), "SPRING LEVER   /   H1Hand", 21, SUB, True)
    label(d, (1264, 26), f'RUA   /   Qwen3-VL-4B   /   Seed {rows[0]["seed"]}', 20, SUB, True, "rt")
    d.line((32, 64, 1264, 64), fill=LINE)
    ms = tick*TICK
    title = ("Read the first two lights" if ms < panel.CHANGE else
             "Read the second panel" if ms < panel.OFF else "Release and hold position")
    label(d, (32, 86), title, 31)
    _, mapping, _ = panel.assignment(rows[0]["seed"], 0)
    for x, key in ((574, "red"), (812, "blue")):
        d.ellipse((x, 90, x+21, 111), fill=COLORS[key])
        label(d, (x+34, 90), f"{key.title()} {mapping[key]} ms", 22)
    label(d, (1264, 90), f"{ms/1000:05.2f} / 20 s", 22, ACCENT, True, "rt")
    d.rectangle((32, 135, 1264, 138), fill=LINE)
    d.rectangle((32, 135, 32+round(1.232*tick), 138), fill=ACCENT)
    for x, row in zip(X, rows):
        branch = row["branch"]
        letter = "AB"[branch]
        colors, _, _ = panel.assignment(row["seed"], branch)
        shown = 2 if ms < panel.CHANGE else 4
        prior = "  ".join(s.upper() for s in colors[:2])
        if shown == 4:
            prior += "   /   "+"  ".join(s.upper() for s in colors[2:])
        label(d, (x, 162), "Run "+letter, 23, FG)
        label(d, (x+SIDE, 164), prior, 19, SUB, True, "rt")
        with Image.open(folder/f"{branch}-{tick}.png") as frame:
            image.paste(frame, (x, 201))
        action = [t for t in row["turns"] if t["tree"]["scene"]["tick"] <= tick][-1]
        raw = action["generation"]["raw"].strip()
        label(d, (x, 821), raw, min(24, 968//max(1, len(raw))), ACCENT, True)
        samples = windows(row["trace"]["lever_rad"])
        for j, (a, b) in enumerate(samples):
            left = x+153*j
            d.rounded_rectangle((left, 875, left+141, 927), radius=8, fill=PANEL)
            value, color = "—", SUB
            if j < shown:
                d.rounded_rectangle((left, 875, left+141, 879), radius=2, fill=COLORS[colors[j]])
            if a <= tick:
                value = f"{(min(b, tick)-a)*TICK} ms"
                color = FG if tick >= b else ACCENT
            label(d, (left+70, 894), value, 20, color, True, "mt")
        label(d, (x, 957), "Measured active intervals", 19, SUB)
        final = row["outcome"]["strict"]
        if tick == 1000:
            label(d, (x+SIDE, 957), "Strict pass" if final else "Strict failure", 20,
                  ACCENT if final else WARN, True, "rt")
        else:
            active = any(a <= tick < b for a, b in samples)
            text = "Switch active" if active else "Released"
            label(d, (x+SIDE, 957), text, 19, ACCENT if active else SUB, True, "rt")
    return image


def replay(rows, active, output, still=None):
    require(not output.exists() and all("\n" not in t["generation"]["raw"].strip()
            for row in rows for t in row["turns"]), "Use a new output and one-line decisions")
    partial = output.with_suffix(".partial.mp4")
    with tempfile.TemporaryDirectory() as tmp, door_environment("h1hand") as env:
        folder = Path(tmp)
        for row in rows:
            args = row, "h1hand", active, row["method"], "live", row["seed"], row["branch"]
            with camera(env.unwrapped) as render:
                trials.audit(*args, env=env, render=render)
            with camera(env.unwrapped, width=SIDE) as render:
                def record(station):
                    if station.ticks % 2:
                        return
                    pair = panel.lights(row["seed"], row["branch"], station.ticks, "live")
                    frame = render(pair, as_image=True)
                    frame.save(folder/f'{row["branch"]}-{station.ticks}.png', compress_level=1)
                trials.audit(*args, env=env, frames=record)
        writer = imageio_ffmpeg.write_frames(str(partial), SIZE, fps=FPS, quality=8, codec="libx264",
                                             macro_block_size=1, output_params=["-threads", "3", "-movflags", "+faststart"])
        writer.send(None)
        try:
            for tick in range(2, 1001, 2):
                image = compose(rows, tick, folder)
                if tick == 470 and still:
                    image.save(still)
                for _ in range(51 if tick == 1000 else 1):
                    writer.send(image.tobytes())
        finally:
            writer.close()
    partial.rename(output)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--study", default="panels", choices=("panels", "timers"))
    p.add_argument("--guide", default="sensed_series")
    p.add_argument("--seed", type=int, default=40462)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--still", type=Path)
    args = p.parse_args()
    replay(*cases(args.seed, args.study, args.guide), args.output, args.still)


if __name__ == "__main__":
    main()
