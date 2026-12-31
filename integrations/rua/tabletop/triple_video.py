"""Replay three measured programs side by side from a single shared tabletop reset."""

import argparse
import io
from functools import lru_cache
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from benchmarks.render import ACCENT, BG, FG, FPS, SUB, font, label

from ..contact.inference import rgb_digest
from ..records import SHARED
from ..report import read, require
from ..rsi import fingerprint
from . import tasks, transfers, update_study, updates
from .calibration import ROOT
from .camera import camera
from .completion import completion
from .shared import DEVELOP
from .video import COLORS, LINE, PANEL, WARN, presentation
from .world import World

SIZE = (1600, 900)
SIDE = 504
LEFT = (24, 548, 1072)
CAPTIONS = {
    "match": ("Match colors", "同色配对", "Place both cubes on matching pads.", "将两个方块放到各自同色的圆垫上。"),
    "stack": ("Build a stack", "叠放", "Stack on white, first cube below.", "在白色圆垫上叠放，先拿的放底下。"),
    "swap": ("Swap positions", "交换位置", "Use white as a temporary stop.", "交换方块位置，先将第一块暂放在白色垫上。"),
}
MESSAGES = {
    "stop": ("Stop here", "原地等候", "Leave both cubes untouched.", "到这里就停，不要再碰任何方块。"),
    "stack": ("Stack", "叠放", "Stack the other cube on top.", "把另一块叠在刚才搬的方块上。"),
    "swap": ("Exchange", "交换原位", "Exchange their original places.", "交换两个方块的原位。"),
}


def followups(rows):
    require([r["task"] for r in rows] == list(updates.TASKS) and update_study.comparable(rows),
            "Expected three messages on the same observed prefix")
    require(len({update_study.decision(r)["generation"]["raw"] for r in rows}) == 3,
            "Choose three distinct responses after delivery")
    for r in rows:
        require(r["guide"] in updates.METHODS and completion(r)["clean_wait"] and
                not update_study.moved_after_stop(r) and len(r["turns"]) == (2 if r["task"] == "stop" else 3),
                "Expected successful, fully observed responses and an explicit final wait")
        for t in r["turns"]:
            value = t["generation"]["raw"].strip()
            require(value.isascii() and "\n" not in value and font(18, True).getlength(value) < SIDE-8,
                    "Expected one command per message that fits the frame")
    return rows


def load(study, method, seed):
    tag = "-development" if seed in (update_study.DEV if study == "updates" else DEVELOP) else ""
    rows = [v["row"] for v in read(ROOT/f"{study}{tag}.jsonl.gz")
            if v["method"] == method and v["row"]["seed"] == seed]
    if study == "updates":
        return followups(rows)
    require([r["task"] for r in rows] == list(tasks.TASKS), "Choose a complete shared-table reset")
    first = [r["turns"][0] for r in rows]
    require(len({t["rgb"] for t in first}) == len({t["role_sha256"] for t in first}) ==
            len({fingerprint(dict(t["tree"], snapshot=None)) for t in first}) == 1,
            "Initial views, observations and system prompts must match")
    require(len({r["instruction"] for r in rows}) == len({t["generation"]["raw"] for t in first}) == 3,
            "Choose three distinct requests and responses")
    for row in rows:
        require(row["color"] and row["guide"] == method and len(row["turns"]) == 2 and
                all(t["result"]["status"] == "succeeded" for t in row["turns"]) and
                row["turns"][1]["generation"]["raw"].strip() == "wait_remaining()",
                "Choose a pair of fully executed program and wait decisions")
        for turn in row["turns"]:
            text = turn["generation"]["raw"].strip()
            require(text.isascii() and "\n" not in text and font(18, True).getlength(text) < SIDE-8,
                    "Choose one-line responses that fit the video")
    return rows


def timeline(row):
    """Use actual receipt durations to locate each action, including the explicit final wait."""
    actions = []
    for t in row["turns"]:
        require(t["tree"]["scene"]["tick"] == len(actions), "Clock discontinuity")
        for leg in t["result"]["legs"]:
            ticks, remainder = divmod(leg["receipt"]["elapsed_ms"], tasks.TICK)
            require(ticks and not remainder and leg["receipt"]["status"] == "succeeded", "Bad measured leg")
            actions.extend([leg["source"]]*ticks)
    require(len(actions) == tasks.HORIZON, "Incomplete episode")
    return actions


def replay(row, **view_angles):
    world, frames, first = World(), [], []
    with camera(world) as view, presentation(world, **view_angles) as side:
        def observe(*, color, projections=None):
            data = view(color=color, projections=projections)
            if projections is None and not first:
                require(rgb_digest(data) == row["turns"][0]["rgb"], "Wrong initial frame")
                first.append(data)
            return data

        def capture(w, state):
            frames.append(side().resize((SIDE, SIDE), Image.Resampling.LANCZOS))

        transfers.audit(row, row["task"], row["seed"], row["guide"], True, world=world,
                        render=observe, frames=capture, shared=True)
    require(len(frames) == tasks.HORIZON, "Missing measured frames")
    return frames, first[0]


@lru_cache
def cjk(path, size):
    return ImageFont.truetype(str(path), size)


def translation(draw, xy, text, path, size=19, color=SUB, anchor="lt"):
    if path:
        draw.text(xy, text, font=cjk(path, size), fill=color, anchor=anchor)


def header(draw, row, tick, language):
    label(draw, (24, 24), "RCL", 26, ACCENT, True)
    changed = row["guide"] in updates.METHODS
    label(draw, (108, 23), "A new message after release" if changed else "One observation, three instructions", 27)
    translation(draw, (620, 27), "松爪后收到新指令" if changed else "同一画面，三项指令", language, 21)
    label(draw, (1576, 25), f"{tick*tasks.TICK/1000:4.2f} / 8.40 s", 24, FG, True, "rt")
    draw.line((24, 69, 1576, 69), fill=LINE, width=2)
    split = "DEVELOPMENT" if row["seed"] in (update_study.DEV if changed else DEVELOP) else "CONFIRMATION"
    label(draw, (24, 859), f'RUA  /  Qwen3-VL-4B    ·    {split} {row["seed"]}    ·    {row["guide"]}', 17, SUB, True)
    label(draw, (1576, 859), "MuJoCo   /   25 Hz   /   Simulation time", 17, SUB, True, "rt")


def intro(row, png, language):
    frame = Image.new("RGB", SIZE, BG)
    draw = ImageDraw.Draw(frame)
    header(draw, row, 0, language)
    label(draw, (52, 105), "Identical RUA camera input", 27)
    translation(draw, (642, 111), "初始观测完全相同", language, 19, anchor="rt")
    frame.paste(Image.open(io.BytesIO(png)).resize((590, 590), Image.Resampling.LANCZOS), (52, 162))
    label(draw, (52, 783), "RGB   /   SHA-256   "+rgb_digest(png)[:24]+"…", 17, SUB, True)
    color = tasks.layout("shared", row["seed"])["color"]
    draw.ellipse((723, 112, 747, 136), fill=COLORS[color])
    label(draw, (767, 109), f"Start with the {color} cube", 27)
    translation(draw, (1536, 112), "先搬"+("红" if color == "red" else "蓝")+"色方块", language, 22, anchor="rt")
    if row["guide"] in updates.METHODS:
        draw.rounded_rectangle((719, 188, 1542, 462), 14, fill=PANEL)
        label(draw, (750, 226), "Move it onto the white pad.", 32)
        label(draw, (750, 283), "Release, retreat and wait for a message.", 28)
        translation(draw, (750, 365), "搬到白色圆垫上，松爪退开，等下一条指令。", language, 25)
        label(draw, (723, 545), row["turns"][0]["generation"]["raw"].strip(), 27, ACCENT, True)
        label(draw, (723, 680), "Same first request, camera and physical trajectory", 22, SUB)
        translation(draw, (723, 732), "三次仿真的首条指令、相机画面和第一段轨迹完全相同。", language, 20)
        return frame
    for i, (title, zh, goal, goal_zh) in enumerate(CAPTIONS.values()):
        y = 177+188*i
        draw.rounded_rectangle((719, y, 1542, y+164), 14, fill=PANEL)
        label(draw, (746, y+21), f"0{i+1}", 21, ACCENT, True)
        label(draw, (812, y+19), title, 25)
        translation(draw, (1509, y+23), zh, language, 20, anchor="rt")
        label(draw, (812, y+71), goal, 23)
        translation(draw, (812, y+114), goal_zh, language)
    label(draw, (719, 781), "Finish open and clear for 400 ms", 20, SUB)
    translation(draw, (1542, 780), "最后张开夹爪并退离，保持 400 毫秒", language, 18, anchor="rt")
    return frame


def compose(tick, clips, language):
    frame = Image.new("RGB", SIZE, BG)
    draw = ImageDraw.Draw(frame)
    header(draw, clips[0][0], tick, language)
    for i, (row, frames, actions) in enumerate(clips):
        x = LEFT[i]
        follow = row["guide"] in updates.METHODS
        title, zh, goal, goal_zh = (MESSAGES if follow else CAPTIONS)[row["task"]]
        if follow and tick < 57:
            title, zh = "First delivery", "先搬到白垫"
        label(draw, (x, 96), f"0{i+1}", 21, ACCENT, True)
        label(draw, (x+48, 92), title, 26)
        translation(draw, (x+SIDE, 97), zh, language, 20, anchor="rt")
        frame.paste(frames[tick-1], (x, 140))
        draw.rectangle((x, 640, x+SIDE-1, 644), fill=LINE)
        draw.rectangle((x, 640, x+round((SIDE-1)*tick/tasks.HORIZON), 644), fill=ACCENT)
        visible = [t for t in row["turns"] if tick > t["tree"]["scene"]["tick"]]
        if follow and tick == 57:
            label(draw, (x, 663), goal, 23)
            translation(draw, (x, 701), goal_zh, language, 20, ACCENT)
        else:
            for j, turn in enumerate(visible[-2:]):
                label(draw, (x, 667+j*30), turn["generation"]["raw"].strip(), 18, FG, True)
        draw.rounded_rectangle((x, 741, x+SIDE-1, 821), radius=10, fill=PANEL)
        if follow and tick == 57:
            label(draw, (x+15, 756), "New instruction", 21, ACCENT, True)
            translation(draw, (x+15, 792), "此时才收到新指令", language, 17)
        elif tick == tasks.HORIZON:
            ok = completion(row)["clean_wait"]
            label(draw, (x+15, 756), "PASS" if ok else "FAIL", 21, ACCENT if ok else WARN, True)
            translation(draw, (x+SIDE-17, 756), "成功" if ok else "未通过", language, 18, anchor="rt")
            o = row["outcome"]
            label(draw, (x+15, 790), f'Lift / release   {o["stages"]}/{o["required"]}    Stable   {o["stable"]}/2',
                  16, SUB, True)
        else:
            state = row["trace"]["ticks"][tick-1]
            label(draw, (x+15, 756), actions[tick-1], 19, ACCENT, True)
            label(draw, (x+15, 790), f'Jaw gap   {state["gap"]*1000:4.1f} mm', 16, SUB, True)
            for j, k in enumerate(tasks.CUBES):
                color = tasks.layout("shared", row["seed"])["palette"][k]
                cx = x+277+j*111
                draw.ellipse((cx, 791, cx+14, 805), fill=COLORS[color])
                rise = round((state["objects"][k][2]-tasks.Z)*1000)
                label(draw, (cx+22, 789), f"{rise:+d} mm", 16, FG, True)
    return frame


def render(rows, output, language, still=None):
    require(not output.exists(), "Choose a new output path")
    clips, initial = [], []
    for row in rows:
        frames, png = replay(row)
        clips.append((row, frames, timeline(row)))
        initial.append(png)
    require(len(set(initial)) == 1, "RUA camera frames must be identical")
    tmp = output.with_suffix(".partial.mp4")
    writer = imageio_ffmpeg.write_frames(str(tmp), SIZE, fps=FPS, quality=8, codec="libx264",
                                        macro_block_size=1, output_params=["-threads", "3", "-movflags", "+faststart"])
    writer.send(None)
    try:
        slide = intro(rows[0], initial[0], language).tobytes()
        for _ in range(3*FPS):
            writer.send(slide)
        for tick in range(1, tasks.HORIZON+1):
            frame = compose(tick, clips, language)
            if tick == 110 and still:
                frame.save(still)
            frame = frame.tobytes()
            pause = tick == tasks.HORIZON or (tick == 57 and rows[0]["guide"] in updates.METHODS)
            for _ in range(1+(3*FPS if pause else 0)):
                writer.send(frame)
    finally:
        writer.close()
    tmp.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", choices=("spelling", "prefixes", "updates"), default="spelling")
    parser.add_argument("--method", default="opposite")
    parser.add_argument("--seed", type=int, default=41600)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--still", type=Path)
    parser.add_argument("--chinese-font", type=Path, help="Optional local Simplified Chinese font for subtitles")
    args = parser.parse_args()
    require(args.study in SHARED, "Use the shared layout")
    render(load(args.study, args.method, args.seed), args.output, args.chinese_font, args.still)


if __name__ == "__main__":
    main()
