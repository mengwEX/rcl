"""Show the two measured G1 waits on identical clocks and fixed world cameras."""

import argparse
import math
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

import imageio_ffmpeg
import mujoco
from PIL import Image, ImageDraw, ImageFont

from benchmarks.walking import dispatch, equal, read, require
from rcl.sim import Humanoid

from . import move_cues as study
from .navigation.camera import project

SIZE, FPS = (1440, 864), 25
BG, FG, SUB, RULE = "#0d1926", "#f4f7f8", "#aec5d8", "#344962"
WARM, MINT, BLUE = "#ffa175", "#59e2bc", "#9fcbff"
CASES = (("dev", 65203), ("test", 65222))


def lens(target, azimuth, elevation, distance):
    cam = mujoco.MjvCamera()
    mujoco.mjv_defaultCamera(cam)
    cam.lookat[:] = target
    cam.azimuth, cam.elevation, cam.distance = azimuth, elevation, distance
    return cam


def peer(case):
    return ("right" if case["side"] == "left" else "left") + ".hand"


def replay(folder, row, feedback, preview):
    """Repeat the stand, motion and wait. Render without changing body state."""
    case = row["case"]
    branch = row["feedback_wait"] if feedback else row["branches"][study.moves.WAIT]
    path = peer(case)
    origin = study.moves.point(row["first"]["after"], path)
    left = path == "left.hand"
    views = [(lens([origin[0]+.012, *origin[1:]], 264 if left else 96, -5, .30), f"zoom{int(feedback)}")]
    if not feedback:
        views.append((lens((.07, 0, .72), 215 if left else 145, -5, 2.22), "robot"))
    trace, observed = [], {}
    with Humanoid("stand", "g1", hold_hands=feedback) as bot:
        _, ready = study.moves.reset(bot, case)
        require(equal(ready, row["ready"]), "Changed standing posture")
        model = bot.u.model
        settings, quality = model.vis.global_, model.vis.quality
        original = settings.offwidth, settings.offheight, quality.offsamples, quality.shadowsize
        start = bot.episode.ticks

        def tick(host, _):
            index = host.episode.ticks-start
            xyz = {s+".hand": host.u.data.site(s+"_hand").xpos.tolist() for s in ("left", "right")}
            if index > 40:
                trace.append({"tick": host.episode.ticks, "positions_m": xyz})
            if preview and index not in (0, 40, 64, 80):
                return
            for view, key in views:
                renderer.update_scene(host.u.data, camera=view)
                cam = mujoco.mjv_averageCamera(*renderer.scene.camera)
                point = project(cam, xyz[path], 512, 512)
                center = project(cam, origin, 512, 512)
                if index == 40:
                    require(point == center, "Camera lost the measured starting point")
                observed[key, index] = point, center
                Image.fromarray(renderer.render()).save(folder/f"{key}-{index}.png", compress_level=1)

        try:
            settings.offwidth = settings.offheight = 512
            quality.offsamples, quality.shadowsize = 2, 1024
            with mujoco.Renderer(model, width=512, height=512) as renderer:
                tick(bot, None)
                bot.on_tick = tick
                first = dispatch(bot, row["first"]["source"], "first")
                require(equal(first, row["first"]), "Different opening")
                wait = dispatch(bot, study.moves.WAIT, "follow")
                require(equal(wait, branch["step"]) and equal(trace, branch["trace"]["samples"]),
                        "Measured hold differs from the archive")
                bot.on_tick = None
        finally:
            settings.offwidth, settings.offheight, quality.offsamples, quality.shadowsize = original
    distances = [0.0]+[1000*math.dist(item["positions_m"][path], origin) for item in trace]
    require(len(distances) == 41, "Incomplete wait")
    return observed, distances


@lru_cache(maxsize=64)
def font(size, family):
    return ImageFont.truetype(family, size)


def panel(folder, name, readings, t, color):
    with Image.open(folder/f"{name}-{t}.png") as frame:
        frame = frame.convert("RGB")
    draw = ImageDraw.Draw(frame)
    (x, y), (a, b) = readings[name, t]
    if name == "robot":
        draw.ellipse((x-16, y-16, x+16, y+16), outline=BG, width=5)
        draw.ellipse((x-16, y-16, x+16, y+16), outline=BLUE, width=3)
        return frame.crop((72, 0, 440, 512))
    if t >= 40:
        draw.line([(a, b), (x, y)], BG, 5)
        draw.line([(a, b), (x, y)], color, 3)
        for ink, width in [(BG, 5), (FG, 2)]:
            draw.ellipse((a-13, b-13, a+13, b+13), outline=ink, width=width)
    draw.ellipse((x-7, y-7, x+7, y+7), fill=color, outline=BG, width=2)
    return frame.crop((16, 48, 496, 432))

def paint(folder, row, records, t, index, chinese):
    pic = Image.new("RGB", SIZE, BG)
    pen = ImageDraw.Draw(pic)
    case = row["case"]

    def label(x, y, en, zh=None, size=20, color=FG, anchor="lt", mono=False):
        text = zh if chinese and zh else en
        family = "DejaVuSansMono.ttf" if mono else str(chinese) if chinese and zh else "DejaVuSans.ttf"
        face = font(size, family)
        pen.text((x, y), text, fill=color, font=face, anchor=anchor)

    path = peer(case)
    current = max(t-40, 0)
    left = path == "left.hand"
    side, name = ("Left", "左手") if left else ("Right", "右手")
    caption = "Development" if index == 0 else "Confirmation"
    zh = "开发" if index == 0 else "确认"
    label(34, 26, "RCL   /   G1 STAND    +    MUJOCO", size=18, color=MINT, mono=True)
    label(1406, 26, f"0{index+1}   /   {caption}    ·    {case['seed']}", f"0{index+1}   /   {zh}组    ·    {case['seed']}",
          size=19, color=SUB, anchor="rt")
    label(34, 64, "How far does the other hand drift?", "等待时，另一只手移了多远？", 35)
    label(1406, 72, f"{row['first']['source']}  →  wait_ms(800)", size=20, color=BLUE, anchor="rt", mono=True)
    pen.line((34, 118, 1406, 118), RULE)
    label(34, 143, "Ordinary wait  /  full view", "普通等待  /  全身视角", 22)
    pic.paste(panel(folder, "robot", records[0][0], t, BLUE), (34, 191))
    label(34, 732, f"{side} hand under observation", f"跟踪{name}位置", 21, BLUE)
    label(34, 775, "Displacement from wait onset", "从等待开始测量三维位移", 19, SUB)
    label(34, 812, "50 Hz   ·   world coordinates", "世界坐标系   ·   每秒采样 50 次", 19, SUB)

    for i, (data, values) in enumerate(records):
        x, color = [(427, WARM), (926, MINT)][i]
        label(x, 143, ("Ordinary wait", "Both hands tracked")[i], ("普通等待", "双手位置反馈")[i], 22, color)
        peak = max(values[:current+1])
        text = f"{peak:5.2f} mm" if t >= 40 else "—"
        label(x+478, 142, text, size=25, color=color, anchor="rt", mono=True)
        pic.paste(panel(folder, f"zoom{i}", data, t, color), (x, 191))
    if t < 40:
        moving = ("Right", "右手") if left else ("Left", "左手")
        label(427, 596, f"{moving[0]} hand target   /   {case['mm']} mm down",
              f"{moving[1]}目标  /  下移 {case['mm']} 毫米", 21, BLUE)
    else:
        label(427, 596, f"{side} hand   /   3D drift   ·   peaks shown above",
              f"{name}  /  三维位移曲线  ·  上方数字为当前峰值", 21)
    timing = f"{(t if t<40 else current)*20:3d} / 800 ms"
    label(1406, 596, ("Move   " if t < 40 else "Wait   ")+timing,
          ("移动   " if t < 40 else "等待   ")+timing, 21, BLUE, "rt")
    x0, x1, y0 = 482, 1380, 790

    def point(i, mm):
        return round(x0+i*(x1-x0)/40), round(y0-mm*4.5)

    for mm in [0, 15, 30]:
        _, y = point(0, mm)
        pen.line((x0, y, x1, y), RULE)
        label(x0-12, y, str(mm), size=17, color=SUB, anchor="rm", mono=True)
    if t >= 40:
        for (_, values), color in zip(records, (WARM, MINT), strict=True):
            line = [point(i, v) for i, v in enumerate(values[:current+1])]
            if len(line) > 1:
                pen.line(line, color, 4, joint="curve")
            x, y = line[-1]
            pen.ellipse((x-5, y-5, x+5, y+5), fill=color)
    for i in (0, 10, 20, 30, 40):
        label(point(i, 0)[0], 813, str(20*i)+" ms", size=16, color=SUB, anchor="mt", mono=True)
    label(439, 636, "mm", size=16, color=SUB, mono=True)
    return pic


def render(out, files, preview=False, chinese=None, control=False):
    require(not out.exists(), "Output already exists")
    if preview:
        out.mkdir(parents=True)
    movie = None
    try:
        for index, (split, seed) in enumerate(CASES):
            path = files[index] if files else study.ROOT / f"g1-{split}.jsonl.gz"
            row, = [r for r in read(path) if r["case"]["seed"] == seed]
            study.inspect(row, study.scenario("g1", seed), control)
            with TemporaryDirectory() as tmp:
                folder = Path(tmp)
                pair = [replay(folder, row, f, preview) for f in (False, True)]
                if preview:
                    for t in (0, 40, 64, 80):
                        paint(folder, row, pair, t, index, chinese).save(out/f"wait-{seed}-{t}.png")
                    continue
                if movie is None:
                    movie = imageio_ffmpeg.write_frames(str(out), SIZE, fps=FPS, codec="libx264", quality=8,
                                                        output_params=["-threads", "2", "-movflags", "+faststart"])
                    movie.send(None)
                for t in range(81):
                    frame = paint(folder, row, pair, t, index, chinese).tobytes()
                    # Nine seconds per probe. Show each wait sample for 120 ms.
                    count = 13 if t == 0 else 53 if t == 80 else 1 if t < 40 else 3
                    for _ in range(count):
                        movie.send(frame)
    finally:
        if movie:
            movie.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--zh-font", type=Path, help="Use Chinese labels with the supplied local font")
    parser.add_argument("--controls", type=Path, nargs=2, metavar=("DEV", "TEST"), help="Separate scripted records")
    args = parser.parse_args()
    render(args.out, args.controls, args.preview, args.zh_font, control=bool(args.controls))


if __name__ == "__main__":
    main()
