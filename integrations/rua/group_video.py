"""Three measured G1 outcomes of one each_seen instruction in independent simulations."""

import argparse
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import imageio_ffmpeg
import mujoco
from PIL import Image, ImageDraw

from benchmarks.walking import dispatch, equal, read, require
from rcl.sim import Humanoid

from . import move_groups as study
from .navigation.camera import project
from .wait_video import BG, BLUE, FG, MINT, RULE, SUB, WARM, font, lens

WIDTH, HEIGHT, FPS = 1536, 944, 25
PANEL, VIEW = 472, 456
SEEDS = (65728, 65729, 65731)
KEYS = (0, 40, 64, 80)
HANDS = ("left.hand", "right.hand")


def record(folder, row, preview):
    case = row["case"]
    decision, = [d for d in row["decisions"] if
                 (d["mode"], d["tag"], d["way"], d["reverse"]) == ("request", "rose", "forward", False)]
    key = study.probe.action(decision["selected"])
    branch = row["branches"][key]
    stats = study.tracking(row["first"], key, branch, case)
    # The independent timed wait is always measured. It is not a model action.
    trace, points, pixels = [], {}, {}
    with Humanoid("stand", "g1") as bot:
        _, ready = study.moves.reset(bot, case)
        require(equal(ready, row["ready"]), "Unexpected standing pose")
        start = bot.episode.ticks
        model = bot.u.model
        q, size = model.vis.quality, model.vis.global_
        previous = size.offwidth, size.offheight, q.offsamples, q.shadowsize
        camera = lens((.13, 0, .97), 157, -16, 1.08)

        def sample(host, _):
            i = host.episode.ticks-start
            xyz = {name: host.u.data.site(name.split(".")[0]+"_hand").xpos.tolist() for name in HANDS}
            points[i] = xyz
            if i > 40:
                trace.append(dict(tick=host.episode.ticks, positions_m=xyz))
            if preview and i not in KEYS:
                return
            renderer.update_scene(host.u.data, camera=camera)
            cam = mujoco.mjv_averageCamera(*renderer.scene.camera)
            pixels[i] = {k: project(cam, p, PANEL, VIEW) for k, p in xyz.items()}
            Image.fromarray(renderer.render()).save(folder/f"{case['seed']}-{i}.png", compress_level=1)

        try:
            size.offwidth, size.offheight = PANEL, VIEW
            q.offsamples, q.shadowsize = 4, 1024
            with mujoco.Renderer(model, width=PANEL, height=VIEW) as renderer:
                sample(bot, None)
                bot.on_tick = sample
                first = dispatch(bot, row["first"]["source"], "first")
                require(equal(first, row["first"]), "First movement differs from the selected record")
                if key == study.moves.WAIT:
                    bot.hold_hand_poses = True
                end = dispatch(bot, key, "follow")
                require(equal(end, branch["step"]) and equal(trace, branch["trace"]["samples"]),
                        "Changed trajectory or ending")
        finally:
            bot.on_tick = None
            size.offwidth, size.offheight, q.offsamples, q.shadowsize = previous

    require(len(points) == 81, "Incomplete trace")
    yaw = first["after"]["scene"]["body_yaw_rad"]
    axes = ((0, 0, 1), (math.cos(yaw), math.sin(yaw), 0))
    readings = {}
    for t, poses in points.items():
        readings[t] = {}
        for k in HANDS:
            pairs = ((points[0][k], points[min(t, 40)][k]), (points[40][k], points[max(t, 40)][k]))
            readings[t][k] = [sum((b-a)*w for a, b, w in zip(p0, p1, axis, strict=True))*1000
                              for (p0, p1), axis in zip(pairs, axes, strict=True)]
    return dict(seed=case["seed"], decision=decision, targets=stats["targets"],
                pixels=pixels, readings=readings, wait=key == study.moves.WAIT)


def paint(folder, records, t, chinese, control):
    sheet = Image.new("RGB", (WIDTH, HEIGHT), BG)
    pen = ImageDraw.Draw(sheet)

    def text(x, y, english, zh="", *, size=22, ink=FG, mono=False, anchor="lt", bold=False, maxwidth=None):
        chinese_text = chinese and zh
        family = str(chinese) if chinese_text else (
            "DejaVuSansMono.ttf" if mono else "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")
        value = zh if chinese_text else english
        face = font(size, family)
        while maxwidth and face.getlength(value) > maxwidth and size > 12:
            size -= 1
            face = font(size, family)
        require(not maxwidth or face.getlength(value) <= maxwidth, "Label exceeds its column")
        pen.text((x, y), value, fill=ink, font=face, anchor=anchor)

    text(38, 26, "RCL     /     G1     /     MuJoCo", mono=True, size=19, ink=MINT)
    codes = {r["decision"]["code"] for r in records}
    common = len(codes) == 1 and bool(next(iter(codes)))
    if common:
        text(768, 26, next(iter(codes)), mono=True, size=21, anchor="mt", ink=MINT, maxwidth=720)
    text(1498, 26, "SCRIPTED CONTROL" if control else "Qwen3-VL-4B   ·   RUA",
         "脚本控制" if control else "", mono=True, size=19, anchor="rt", ink=SUB)
    text(38, 66, "Move every hand that rose at least 12 mm", "让上升至少 12 毫米的手向前移",
         size=43, bold=True)
    text(39, 129, "Move forward 24 mm in 800 ms. Move both together if both qualify. Skip if neither did.",
         "每只符合条件的手用 800 毫秒向前移 24 毫米。两只都符合就同时动，都不符合就跳过。", size=23, ink=SUB)
    text(1498, 83, f"{t*20:>4} / 1600 ms", mono=True, anchor="rt", size=25)
    for i, rec in enumerate(records):
        x = 38 + 494*i
        points = rec["pixels"]
        measures = rec["readings"][t]
        cols = ([k for k, (dz, _) in measures.items() if dz >= 12] if t >= 40 else [])
        tag = (("Neither hand", "都未上升"), ("One hand", "一只手上升"), ("Both hands", "两只手上升"))[len(cols)]
        title = tag if t >= 40 else ("Measuring height", "测量高度变化")
        text(x, 189, *title, size=26, ink=MINT if cols else BLUE, bold=True)
        text(x+PANEL, 191, f"G1   {rec['seed']}", size=18, ink=SUB, anchor="rt", mono=True)
        with Image.open(folder/f"{rec['seed']}-{t}.png") as frame:
            sheet.paste(frame, (x, 230))
        for k, (u, v) in points[t].items():
            active = k in cols
            color = MINT if active else BLUE if t < 40 else FG
            start = 40 if t > 40 else 0
            path = [(x+points[j][k][0], 230+points[j][k][1]) for j in range(start, t+1) if j in points]
            for ink, width in ((BG, 6), (color, 3)):
                if len(path) > 1:
                    pen.line(path, ink, width)
                pen.ellipse((x+u-12, 230+v-12, x+u+12, 230+v+12), outline=ink, width=width)
            pen.ellipse((x+u-3, 230+v-3, x+u+3, 230+v+3), fill=color)
        text(x, 706, "G1 hand", "G1 双手", size=17, ink=SUB)
        text(x+264, 706, "Height (mm)", "升降 (毫米)", size=17, ink=SUB, anchor="rt")
        text(x+PANEL, 706, "Forward (mm)", "向前 (毫米)", size=17, ink=SUB, anchor="rt")
        for j, k in enumerate(HANDS):
            y = 741 + j*39
            dz, forward = measures[k]
            color = MINT if k in cols else FG
            text(x, y, ("Left", "Right")[j], ("左手", "右手")[j], ink=color, size=22)
            text(x+264, y, f"{dz:+.1f}", mono=True, ink=color, anchor="rt", size=23)
            amount = "—" if t <= 40 else f"{forward:+.1f}"
            text(x+PANEL, y, amount, ink=FG if t <= 40 else MINT if k in rec["targets"] else SUB,
                 mono=True, size=23, anchor="rt")
        pen.line((x, 822, x+PANEL, 822), RULE, 2)
        if t < 40:
            text(x, 841, "Measure both hands independently", "分别测量两只手", size=19, ink=BLUE)
        elif rec["decision"]["selected"] is None:
            text(x, 841, "Invalid reply · independent wait", "答复无效，单独测量等待", size=19, ink=WARM)
        elif rec["wait"]:
            text(x, 841, "Skipped · independent wait", "跳过动作，单独测量等待", size=19, ink=BLUE)
        elif common:
            labels = {("left.hand",): ("Left hand", "左手前移"),
                      ("right.hand",): ("Right hand", "右手前移"),
                      HANDS: ("Both hands together", "双手同时前移")}
            text(x, 841, *labels[tuple(sorted(rec["targets"]))], size=19, ink=MINT)
        else:
            call = rec["decision"]["code"]
            text(x, 841, call, mono=True, size=18, ink=MINT, maxwidth=PANEL)
        if common and t == 80:
            ok = rec["passed"]
            text(x+PANEL, 841, "PASS" if ok else "FAIL", "通过" if ok else "未通过",
                 ink=MINT if ok else WARM, anchor="rt", bold=True, size=19)

    pen.rectangle((38, 887, 1498, 891), RULE)
    pen.rectangle((38, 887, 38+round(t/80*1460), 891), BLUE if t < 40 else MINT)
    pen.rectangle((767, 883, 769, 895), FG)
    text(38, 908, "Measured height change", "实测高度变化", ink=SUB, size=17)
    text(1498, 908, "Follow-up or measured wait   /   20 ms samples", "后续动作或等待测量   /   每 20 毫秒采样",
         ink=SUB, size=17, anchor="rt")
    return sheet


def render(out, control=None, chinese=None, preview=False):
    require(not out.exists(), "Choose a fresh output path")
    if preview:
        out.mkdir(parents=True)
    source = control or study.ROOT/"g1-test.jsonl.gz"
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        rows = [row for row in read(source) if row["case"]["seed"] in SEEDS]
        require(tuple(row["case"]["seed"] for row in rows) == SEEDS, "Missing or reordered starts")
        records = []
        for seed, row in zip(SEEDS, rows, strict=True):
            marks, _ = study.inspect(row, study.scenario("g1", seed), control=bool(control))
            rec = record(folder, row, preview)
            rec["passed"] = marks["request", "rose", "forward", False]["passed"]
            records.append(rec)
            print(seed, rec["decision"]["code"], rec["targets"], rec["passed"], flush=True)
        require(len({r["decision"]["user"] for r in records}) == 1, "Different operator requests")
        if preview:
            for t in KEYS:
                paint(folder, records, t, chinese, bool(control)).save(out/f"g1-{t}.png")
            return
        writer = imageio_ffmpeg.write_frames(str(out), (WIDTH, HEIGHT), fps=FPS, codec="libx264",
                                            quality=8, output_params=["-threads", "2", "-movflags", "+faststart"])
        writer.send(None)
        try:
            for t in range(81):
                frame = paint(folder, records, t, chinese, bool(control)).tobytes()
                # Slow down the 20 ms samples. Pause at the decision and both boundaries.
                count = 20 if t == 0 else 52 if t == 40 else 66 if t == 80 else 4
                for _ in range(count):
                    writer.send(frame)
        finally:
            writer.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--controls", type=Path, help="Separate scripted G1 confirmation archive")
    parser.add_argument("--zh-font", type=Path, help="Chinese labels with a local font")
    parser.add_argument("--preview", action="store_true", help="Save four stills in a new directory")
    args = parser.parse_args()
    render(args.out, args.controls, args.zh_font, args.preview)
