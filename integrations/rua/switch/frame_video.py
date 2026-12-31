"""Reproduce a coincidental pass, the counterexample, and a time-scoped correction from development."""

import argparse
import subprocess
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
from . import echo, numbered, panel, trials
from .camera import camera
from .signals import HORIZON, TICK, TOLERANCE, windows

SEED = 43520
CASES = (("rows", "map_rows_back", 0), ("rows", "map_rows_back", 2), ("frames", "per_frame_back", 2))
X = (24, 528, 1032)
SIZE = (1536, 1072)
HOLD = {2: 25, 340: 50, HORIZON: 50}
CAPTIONS = (
    (0, "Remember the first panel’s right light. It sets the third hold.",
     "记住第一屏的右灯，第三次按压要用它决定时长。"),
    (3600, "Red in A means 1000 ms. Blue in B and C means 400 ms.",
     "A 的右灯是红色，按 1000 毫秒。B 和 C 是蓝色，按 400 毫秒。"),
    (7000, "All three now see the same red lights. Use the new left light for hold four.",
     "第二屏全是红灯。第四次按压要用这一屏的左灯。"),
    (9800, "A and B refer to the new right light. C refers to the earlier one.",
     "A 和 B 读了第二屏的右灯，C 读的是第一屏的右灯。"),
    (13000, "A and B both hold for 980 ms. Only A needed that long.",
     "A 和 B 都按了 980 毫秒。只有 A 需要按这么久。"),
    (16500, "In C the form fixed the panel. RUA chose the side and both durations.",
     "C 的表单限定了读哪一屏，左右和两种时长仍由 RUA 选择。"),
    (20200, "A passes by coincidence. B misses by 580 ms. C uses the right rule.",
     "A 碰巧过关。B 多按了 580 毫秒。C 的规则和时长都正确。"),
)


def cases():
    rows, active = [], None
    for name, method, branch in CASES:
        settings = read_json(ROOT/f"{name}-policy.json")["active"]
        require(active is None or active == settings, "Actuator settings must agree")
        active = settings
        row, = (r for arm in read(ROOT/f"{name}-development.jsonl.gz") if arm["name"] == method
                for r in arm["rows"] if r["seed"] == SEED and r["branch"] == branch)
        require(row["robot"] == "h1hand" and row["vision"] == "live" and row["trace"]["ticks"] == HORIZON
                and row["method"] == method and len(row["turns"]) == 3 and
                all(t["receipt"]["status"] == "succeeded" for t in row["turns"]), "Changed case")
        rows.append(row)
    a, b, c = rows
    require(a["instruction"] == b["instruction"] == c["instruction"] == numbered.instruction(SEED)
            and a["trace"] == b["trace"] and a["trace"]["lever_rad"][:341] == c["trace"]["lever_rad"][:341]
            and a["turns"][0]["rgb"] != b["turns"][0]["rgb"] == c["turns"][0]["rgb"]
            and len({r["turns"][1]["rgb"] for r in rows}) == 1
            and [r["outcome"]["strict"] for r in rows] == [True, False, True], "Unexpected paired evidence")
    for i, row in enumerate(rows):
        first, second, wait = row["turns"]
        selector = "second.right" if i < 2 else "first.right"
        require(first["generation"]["raw"] == "1 1000\n2 400" and second["tree"]["scene"]["tick"] == 340
                and second["generation"]["raw"] == f"1 {selector}\n2 second.left\nred 1000\nblue 400"
                and wait["generation"]["raw"] == "wait_remaining()", "Unexpected program")
    return rows, active


def capture(folder, rows, active):
    """Verify the decision pixels and physics, then render the original simulator camera every 40 ms."""
    with door_environment("h1hand") as env, camera(env.unwrapped) as render:
        for i, row in enumerate(rows):
            def frame(station):
                if station.ticks > 0 and station.ticks % 2 == 0:
                    lights = echo.lights(SEED, row["branch"], station.ticks, "live")
                    render(lights, as_image=True).save(folder/f"{i}-{station.ticks}.png", compress_level=1)
            trials.audit(row, "h1hand", active, row["method"], "live", SEED, row["branch"],
                         env=env, render=render, frames=frame)
            print(row["method"], row["branch"], row["outcome"]["measured_ms"], flush=True)


def legend(d, x, y, color, text):
    d.ellipse((x, y, x+20, y+20), fill=COLORS[color])
    label(d, (x+32, y+1), text, 20, FG, True)


def compose(rows, tick, folder):
    image = Image.new("RGB", SIZE, BG)
    d = ImageDraw.Draw(image)
    ms = tick*TICK
    label(d, (24, 21), "RCL", 24, ACCENT, True)
    label(d, (96, 24), "H1Hand   /   Signal memory", 20, SUB)
    label(d, (768, 23), "RUA   /   Qwen3-VL-4B   /   43520", 19, SUB, True, "mt")
    label(d, (1512, 22), f"{ms/1000:05.2f} / 20 s", 22, ACCENT, True, "rt")
    label(d, (24, 64), "Press 3 uses the first panel’s right light", 34)
    legend(d, 1078, 71, "red", "Red 1000 ms")
    legend(d, 1304, 71, "blue", "Blue 400 ms")
    d.rectangle((24, 121, 1511, 124), fill=LINE)
    d.rectangle((24, 121, 24+round(1487*tick/HORIZON), 124), fill=ACCENT)
    for i, (x, row) in enumerate(zip(X, rows)):
        first, second, wait = row["turns"]
        title = "Choose panel and side" if i < 2 else "Panel fixed per position"
        label(d, (x, 148), "ABC"[i], 22, ACCENT, True)
        label(d, (x+34, 148), title, 22)
        label(d, (x+480, 151), f'Branch {row["branch"]}', 18, SUB, True, "rt")
        with Image.open(folder/f"{i}-{tick}.png") as frame:
            image.paste(frame, (x, 186))

        old, new, *_ = echo.assignment(SEED, row["branch"])
        label(d, (x, 687), "First right", 20, SUB)
        legend(d, x+120, 686, old[1], old[1].title())
        label(d, (x+238, 687), "Second left", 20, SUB)
        if ms >= panel.CHANGE:
            legend(d, x+375, 686, new[0], new[0].title())
        else:
            label(d, (x+406, 688), "—", 20, SUB)
        d.line((x, 727, x+480, 727), fill=LINE)

        decided = tick >= second["tree"]["scene"]["tick"]
        raw = (second if decided else first)["generation"]["raw"].splitlines()
        label(d, (x, 748), "RUA", 19, SUB, True)
        label(d, (x+72, 746), raw[0], 23, WARN if decided and i < 2 else ACCENT, True)
        label(d, (x+72, 780), raw[1], 23, FG, True)
        if decided:
            label(d, (x+332, 748), raw[2], 18, SUB, True)
            label(d, (x+332, 781), raw[3], 18, SUB, True)

        targets = numbered.goals(SEED, row["branch"])
        intervals = windows(row["trace"]["lever_rad"])
        d.rectangle((x+286, 821, x+379, 937), fill=PANEL)
        for y, text in ((828, "Press"), (865, "Target ms"), (903, "Actual ms")):
            label(d, (x, y), text, 19, SUB)
        for j, (start, end) in enumerate(intervals):
            mid = x+148+j*92
            goal = targets[j]
            label(d, (mid, 828), str(j+1), 19, ACCENT if j == 2 else SUB, True, "mt")
            label(d, (mid, 865), str(goal) if j < 3 or ms >= panel.CHANGE else "—", 21, FG, True, "mt")
            value = (min(end, tick)-start)*TICK
            tone = ACCENT if tick < end else (WARN if abs(value-goal) > TOLERANCE else FG)
            label(d, (mid, 903), str(value) if tick >= start else "—", 21, tone if tick >= start else SUB, True, "mt")

        waiting = tick >= wait["tree"]["scene"]["tick"]
        if waiting:
            status = wait["generation"]["raw"]
        elif decided:
            status = "Wrong panel for press 3" if i < 2 else "Correct panel for press 3"
        else:
            status = "First two holds are fixed"
        label(d, (x, 961), status, 20, WARN if decided and i < 2 and not waiting else SUB, True)
        if tick == HORIZON:
            error = row["outcome"]["measured_ms"][2]-targets[2]
            reason = ("Pass · Wrong lamp, same color", f"Fail · {error} ms too long", "Pass · Correct lamp")[i]
            label(d, (x, 1001), reason, 24, WARN if i == 1 else ACCENT)
        else:
            phase = ("Remember the first panel" if ms < panel.CHANGE else
                     "The second panel is visible" if ms < panel.OFF else "Keep the door closed")
            label(d, (x, 1001), phase, 21)
    return image


def subtitles(movie, folder, target):
    """Two optional text tracks. Do not add captions to the camera input."""
    args = [imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-n", "-i", str(movie)]
    length = (HORIZON//2+sum(HOLD.values()))*1000//FPS
    for col, lang in enumerate(("eng", "zho"), 1):
        path = folder/f"{lang}.srt"
        with path.open("w", encoding="utf-8") as stream:
            for number, item in enumerate(CAPTIONS, 1):
                start = item[0]
                end = CAPTIONS[number][0] if number < len(CAPTIONS) else length
                stream.write(f"{number}\n00:00:{start//1000:02d},{start%1000:03d} --> "
                             f"00:00:{end//1000:02d},{end%1000:03d}\n{item[col]}\n\n")
        args.extend(["-i", str(path)])
    subprocess.run([*args, "-map", "0:v", "-map", "1:s", "-map", "2:s", "-c:v", "copy", "-c:s", "mov_text",
                    "-metadata:s:s:0", "language=eng", "-metadata:s:s:1", "language=zho",
                    "-disposition:s:0", "0", "-disposition:s:1", "0", "-movflags", "+faststart", str(target)],
                   check=True)


def render(rows, folder, output, still=None):
    partial = output.with_suffix(".partial.mp4")
    require(not output.exists() and not partial.exists(), "Choose a fresh video path")
    movie = folder/"silent.mp4"
    writer = imageio_ffmpeg.write_frames(str(movie), SIZE, fps=FPS, quality=8, codec="libx264",
                                         macro_block_size=1, output_params=["-threads", "3", "-movflags", "+faststart"])
    writer.send(None)
    try:
        for tick in range(2, HORIZON+1, 2):
            frame = compose(rows, tick, folder)
            if still and tick == HORIZON:
                frame.save(still)
            pixels = frame.tobytes()
            for _ in range(1+HOLD.get(tick, 0)):
                writer.send(pixels)
    finally:
        writer.close()
    subtitles(movie, folder, partial)
    partial.rename(output)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--still", type=Path)
    args = p.parse_args()
    rows, active = cases()
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        capture(folder, rows, active)
        render(rows, folder, args.output, args.still)


if __name__ == "__main__":
    main()
