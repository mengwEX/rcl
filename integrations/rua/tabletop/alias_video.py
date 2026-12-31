"""Replay a spelling-only change and a non-equivalent choice on a different reset."""

import argparse
import io
import json
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw

from benchmarks.render import ACCENT, BG, FG, FPS, SUB, font, label
from rcl import macro, script

from ..report import read, require
from . import equivalent, patterns, tasks, transfers, trials
from . import triple_video as trip
from .calibration import ROOT
from .completion import completion
from .video import COLORS, LINE, PANEL, WARN

CASES = ((52003, "opposite"), (52003, "same_ids_back"), (52012, "same_ids_back"))
RAW = "tool.apply(transfer,@blue,@red,p,q)"
LISTED = "tool.apply(transfer,@blue,@red,@blue,@red)"


def load():
    selected = {(r["seed"], r["guide"]): r for entry in read(ROOT/"equivalent.jsonl.gz")
                if (r := entry["row"])["task"] == "match" and (r["seed"], r["guide"]) in CASES}
    a, b, c = rows = [selected[key] for key in CASES]
    require(len({r["instruction"] for r in rows}) == 1 and equivalent.prefix(a, 1) == equivalent.prefix(b, 1),
            "Expected identical requests and a paired opening on the first reset")
    library = patterns.library("named")
    for i, row in enumerate(rows):
        first, last = row["turns"]
        tree = first["tree"]
        require(first["generation"]["raw"] == RAW, "Expected the same first response in all three episodes")
        _, prompt = transfers.prompt(tree, row["instruction"], [], trials.LIMIT, row["guide"])
        offered = json.loads(prompt)["available_calls"]
        require(LISTED in offered and RAW not in offered, "Changed menu")
        ids = [tree["scene"]["objects"][name]["tags"] for name in "abpq"]
        pads = [["red"], ["blue"]] if i == 2 else [["blue"], ["red"]]
        require(ids == [["blue"], ["red"]]+pads, "Changed colors")
        raw, listed = [macro.bind(s, tree, library=library, tags=True) for s in (RAW, LISTED)]
        require((raw == listed) == (i != 2), "Unexpected transfer sequence")
        if i == 1:
            require(first["result"]["matched_call"] == LISTED and first["result"]["bound"] == raw and
                    last["generation"]["raw"] == script.REST and completion(row)["clean_wait"],
                    "Expected the menu to preserve the whole plan")
        else:
            require(last["generation"]["raw"] == RAW and row["trace"]["used"] == 0 and all(
                t["result"]["error"]["code"] == "NO_CHOICE" and not t["result"]["legs"] for t in row["turns"]),
                "Expected two refusals with no motion dispatched")
    return rows


def clips():
    rows = load()
    shots = [trip.replay(row, azimuth=165, elevation=-34) for row in rows]
    require(shots[0][1] == shots[1][1] != shots[2][1], "Opening camera mismatch")
    cameras = [Image.open(io.BytesIO(raw)).resize((trip.SIDE, trip.SIDE), Image.Resampling.LANCZOS)
               for _, raw in shots]
    return cameras, [frames for frames, _ in shots], trip.timeline(rows[1])


def compose(data, tick, language):
    cameras, frames, actions = data
    image = Image.new("RGB", trip.SIZE, BG)
    d = ImageDraw.Draw(image)
    zh = trip.translation
    label(d, (24, 22), "RCL", 27, ACCENT, True)
    label(d, (110, 22), "Blue first. Put each cube on its matching pad.", 27)
    zh(d, (749, 20), "先搬蓝块，分别放到同色圆垫上。", language, 24, FG)
    label(d, (1576, 26), f"SIM   {tick*.04:4.2f} s" if tick else "RUA   /   RGB", 22, SUB, True, "rt")
    for x, name, code in ((24, "RUA", RAW), (795, "Menu", LISTED)):
        label(d, (x, 77), name, 21, SUB, True)
        prefix = "tool.apply(transfer,@blue,@red,"
        label(d, (x+85, 74), prefix, 24, FG, True)
        label(d, (x+85+font(24, True).getlength(prefix), 74), code[len(prefix):], 24, ACCENT, True)
    for i, x in enumerate(trip.LEFT):
        seed, _ = CASES[i]
        title = ("Exact copy", "Aliases on", "Aliases on")[i]
        subtitle = ("逐字匹配", "允许等价名称", "允许等价名称")[i]
        label(d, (x, 134), f"{'ABC'[i]}   {title}", 23, FG)
        zh(d, (x+215, 132), subtitle, language, 19)
        label(d, (x+trip.SIDE, 137), f"#{seed}", 19, SUB, True, "rt")
        image.paste(frames[i][tick-1] if tick else cameras[i], (x, 174))
        d.rectangle((x, 678, x+trip.SIDE-1, 732), fill=PANEL)
        colors = ["blue", "red"] if i != 2 else ["red", "blue"]
        for j, (key, color) in enumerate(zip("pq", colors)):
            left = x+26+j*239
            label(d, (left, 696), key+" =", 21, FG, True)
            label(d, (left+60, 696), "@"+color, 21, COLORS[color], True)
        if not tick:
            text = ("Names differ", "Same ordered transfers", "Destinations reversed")[i]
            sub = ("名称写法不同", "两次搬运完全一致", "两个目的地恰好对调")[i]
            color = FG
        elif i == 1:
            color = ACCENT
            if tick == tasks.HORIZON:
                text, sub = "Both cubes delivered", "两块同色归位，主动等待，验收通过"
            elif actions[tick-1].startswith("wait"):
                text, sub = script.REST, "已松爪退开，等待剩余时间"
            else:
                text, sub = actions[tick-1], "已匹配同一搬运计划，按回执继续"
        else:
            color = WARN
            text = "NO_CHOICE  × 2"
            sub = "名称未逐字匹配，没有派发动作" if i == 0 else "搬运计划不同，没有派发动作"
        label(d, (x+10, 756), text, 23, color, i == 1 and 0 < tick < tasks.HORIZON)
        zh(d, (x+10, 794), sub, language, 20, FG)
    d.line((24, 839, 1576, 839), fill=LINE, width=2)
    if tick:
        d.line((24, 839, 24+round(1552*tick/tasks.HORIZON), 839), fill=ACCENT, width=2)
    caption = ("A and B share the same input. C is a different reset." if not tick else
               "MuJoCo replay   /   A and C held by the recorder   /   B executes RCL")
    note = "前两栏输入相同，第三栏是另一个起点。" if not tick else "两侧由记录器保持，中间执行模型写出的动作。"
    label(d, (24, 859), caption, 20, SUB)
    zh(d, (1576, 856), note, language, 19, SUB, "rt")
    return image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--chinese-font", type=Path)
    args = parser.parse_args()
    tmp = args.output.with_suffix(".partial.mp4")
    require(not args.output.exists() and not tmp.exists(), "Choose a new output name")
    data = clips()
    writer = imageio_ffmpeg.write_frames(str(tmp), trip.SIZE, fps=FPS, quality=8, codec="libx264",
                                        macro_block_size=1, output_params=["-threads", "3", "-movflags", "+faststart"])
    writer.send(None)
    try:
        for tick in range(tasks.HORIZON+1):
            frame = compose(data, tick, args.chinese_font).tobytes()
            count = {0: 5*FPS, tasks.HORIZON: 1+3*FPS}.get(tick, 1)
            for _ in range(count):
                writer.send(frame)
    finally:
        writer.close()
    tmp.rename(args.output)


if __name__ == "__main__":
    main()
