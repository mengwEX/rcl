"""Render three recorded RUA interactions directly from measured MuJoCo joint traces."""

import argparse
import hashlib
import math
import os
import subprocess
from functools import lru_cache
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .assets import DEFAULT
from .report import HERE, read, require, verify
from .workcell import Bench

SIZE = (1280, 720)
DARK, CARD, WHITE = "#0e1925", "#172737", "#f2f7fa"
MUTE, GREEN, YELLOW, RED = "#a9bfd0", "#70e8c0", "#ffcf76", "#ff9482"
HEADINGS = {102: "Offset from a marker", 103: "Follow a moving target", 174: "Stop when a reach falls short"}
CAPTIONS = {
    102: "Left tool  /  red point + [35, −30, −25] mm  /  open gripper",
    103: "Left tool  /  follow the blue point  /  open gripper",
    174: "Left tool  /  red point + [25, 30, 25] mm  /  open gripper",
}


@lru_cache(maxsize=None)
def font(scale, style="regular"):
    face = {"regular": "DejaVuSans", "bold": "DejaVuSans-Bold", "mono": "DejaVuSansMono"}[style]
    return ImageFont.truetype(face+".ttf", scale)


def box(pen, xy, color, radius=14):
    pen.rounded_rectangle(xy, radius=radius, fill=color)


def panel(rgb, row, i, tick, state, phase, local):
    image = Image.new("RGB", SIZE, DARK)
    pen = ImageDraw.Draw(image)

    def label(x, y, text, scale=19, color=WHITE, style="regular", anchor="la"):
        pen.text((x, y), str(text), font=font(scale, style), fill=color, anchor=anchor)

    step = row["steps"][i]
    case = row["seed"]
    moved = row["family"] == "changed" and (i > 0 or phase == "moved")
    points = row["final_points"] if moved else row["points"]
    request = row["goals"]["left"]
    goal = [p+d/1000 for p, d in zip(points[request["ref"]], request["offset_mm"])]
    dist = math.dist(state["position_m"], goal)*1000
    closed = state["fraction"]*100
    if phase in ("pass", "miss", "moved"):
        require(abs(dist-step["evaluation"]["errors"]["left"]["mm"]) < 1e-6, "End state changed")
    label(40, 21, "RCL", 23, GREEN, "bold")
    label(113, 24, "ROBOT CONTROL LANGUAGE", 17, MUTE, "bold")
    label(1240, 24, f"MUJOCO    /    X5    /    SEED {case}", 17, MUTE, "bold", "ra")
    pen.line((40, 61, 1240, 61), fill="#334656", width=1)
    label(40, 79, HEADINGS[case], 33, WHITE, "bold")
    label(40, 129, CAPTIONS[case], 21, MUTE)
    image.paste(rgb.resize((704, 440), Image.Resampling.LANCZOS), (40, 185))
    box(pen, (768, 185, 1240, 625), CARD)
    label(792, 205, "RUA    /    Qwen3-VL-4B", 18, GREEN, "bold")
    label(1215, 205, f"TURN {i+1}", 17, MUTE, "bold", "ra")
    label(792, 249, "Generated program", 18, MUTE)
    commands = step["source"].replace(").", ")\n.").splitlines()
    require(len(commands) == 2, "Unexpected trace")
    current = 0 if local <= 20 else 1
    for index, line in enumerate(commands):
        y = 285+39*index
        if index == current and phase == "running":
            box(pen, (783, y-6, 1225, y+25), "#204942", 6)
        ink = MUTE if phase == "miss" and index > current else WHITE
        require(pen.textlength(line, font=font(19, "mono")) <= 424, "Code exceeds panel")
        label(792, y, line, 19, ink, "mono")
    pen.line((792, 372, 1215, 372), fill="#3c5061")
    label(792, 391, "Tool error", 18, MUTE)
    label(1014, 391, "Gripper closed", 18, MUTE)
    label(792, 420, f"{dist:.1f} mm", 30, GREEN if dist <= 15 else WHITE, "bold")
    label(1014, 420, f"{closed:.1f}%", 30, GREEN if abs(closed-request["percent"]) <= 8 else WHITE, "bold")
    label(792, 466, "Limit 15 mm", 16, MUTE)
    label(1014, 466, "Target 0% ± 8 pp", 16, MUTE)
    status, sub, ink = {
        "plan": ("Plan checked", f"{step['generation']['output_tokens']} generated tokens, ready to run", WHITE),
        "running": (("Moving to the point" if current == 0 else "Opening the gripper"),
                    "Measured at each control tick", GREEN),
        "moved": ("Target shifted", "Read the next RGB observation", YELLOW),
        "pass": ("Task complete", "Both arms within the requested limits", GREEN),
        "miss": ("Point outside tolerance", "Gripper action cancelled", RED),
    }[phase]
    label(792, 524, status, 24, ink, "bold")
    label(792, 565, sub, 18, MUTE)
    total = len(row["trace"])-1
    box(pen, (40, 652, 744, 658), "#304255", 3)
    if tick:
        box(pen, (40, 652, 40+round(704*tick/total), 658), GREEN, 3)
    label(40, 672, "Camera view  /  registered marker IDs", 16, MUTE)
    label(744, 672, f"{tick*.04:.2f} / {total*.04:.2f} s", 16, WHITE, "mono", "ra")
    label(1240, 663, "Measured motion at 0.5×   •   pauses for review", 17, MUTE, "regular", "ra")
    return image


def scene(bench, row):
    verify(row)
    bench.reset(row["points"], row["colors"])
    rig = bench.rig
    tick = 0

    def frame(phase, t):
        rig.data.qpos[:] = np.array(row["trace"][tick]).ravel()
        rig.mj.mj_forward(rig.model, rig.data)
        rgb = bench.rgb()
        if phase == "plan":
            require(hashlib.sha256(rgb.tobytes()).hexdigest() == step["rgb_sha256"], "Camera mismatch")
        return panel(rgb, row, i, tick, bench.driver.state()["left"], phase, t)

    for i, step in enumerate(row["steps"]):
        yield frame("plan", 0), 35 if i == 0 else 22
        ticks = step["receipt"]["elapsed_ms"]//40
        for t in range(1, ticks+1):
            tick += 1
            yield frame("running", t), 2
        if row["family"] == "changed" and not i:
            bench.place(row["final_points"], row["colors"])
            yield frame("moved", ticks), 34
        else:
            yield frame("pass" if step["evaluation"]["passed"] else "miss", ticks), 37
    require(tick+1 == len(row["trace"]), "Incomplete joint replay")


def main():
    os.environ.setdefault("MUJOCO_GL", "egl")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--assets", type=Path, default=DEFAULT)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--seed", type=int, choices=HEADINGS)
    p.add_argument("--still", action="store_true", help="Render the first frame to PNG")
    args = p.parse_args()
    if args.out.exists():
        raise FileExistsError(args.out)
    rows = list(read(HERE/"holdout.jsonl.gz"))
    chosen = [r for r in rows if r["variant"] == "offset" and r["seed"] in HEADINGS
              and (args.seed is None or r["seed"] == args.seed)]
    bench = Bench(args.assets, args.assets)
    try:
        if args.still:
            next(scene(bench, chosen[0]))[0].save(args.out)
            return
        command = [imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-n", "-f", "rawvideo",
                   "-s", "1280x720", "-pix_fmt", "rgb24", "-r", "25", "-i", "-", "-an"]
        if args.out.suffix == ".gif":
            command.extend(["-filter_complex", "fps=10,scale=832:-1:flags=lanczos,split[a][b];"
                            "[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=3", "-loop", "0"])
        else:
            command.extend(["-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart"])
        with subprocess.Popen(command+[str(args.out)], stdin=subprocess.PIPE) as process:
            for row in chosen:
                for frame, count in scene(bench, row):
                    payload = frame.tobytes()
                    for _ in range(count):
                        process.stdin.write(payload)
                print("Rendered seed", row["seed"], flush=True)
        if process.returncode:
            raise RuntimeError("Video encoding failed")
    finally:
        bench.close()


if __name__ == "__main__":
    main()
