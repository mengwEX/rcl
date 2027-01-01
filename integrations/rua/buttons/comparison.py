"""Synchronize three physically replayed choices from the calibrated switch experiment."""

import argparse
from io import BytesIO
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw

from benchmarks.render import font, label
from benchmarks.walking import read, require

from . import names as n
from . import requests as q
from .spec import DEPTH_UM, KEYS, TICK, WINDOW
from .video import ALERT, BG, COLORS, FPS, INK, LIGHT, LINE, SUB, capture

SIZE = (1856, 1056)
WIDTH = 576
TITLES = {"ids": "IDs only", "observed": "Color table + IDs", "tagged": "Color table + tags"}
MARKS = {"correct": "Match", "keys": "Wrong switch", "order": "Wrong order",
         "duration": "Wrong duration", "fault": "Execution fault",
         "unwanted_press": "Unexpected press", "unwanted_wait": "Unexpected wait"}


def trials(row, requests):
    """Each column gets exactly the same sentence, image and menu order."""
    marks, _ = n.inspect(row, row["case"]["seed"])
    choices = {(a["intent"], a["reverse"], a["mode"]): a
               for a in row["answers"] if a["language"] == "en"}
    for intent, reverse in requests:
        result = []
        for key in n.MODES:
            answer = choices[intent, reverse, key]
            require(answer["code"] in row["branches"], "Rejected decisions cannot be animated")
            result.append((answer, marks["en", intent, reverse, key]))
        yield result


def timeline(draw, x, colors, samples, tick, end):
    """Common horizontal time scale. Stop advancing and counting at each program's end."""
    left, right = x+124, x+WIDTH-103
    scale = (right-left)/end
    label(draw, (x, 729), "TRAVEL", 17, SUB)
    label(draw, (left, 729), "4 ms samples   /   dashed at 5 mm", 17, SUB)
    label(draw, (x+WIDTH, 729), "Active", 17, SUB, anchor="rt")
    draw.line((x, 762, x+WIDTH, 762), LINE)
    for index, (key, name) in enumerate(zip(KEYS, colors, strict=True)):
        y, color = 794+index*56, COLORS[name]
        active = samples[tick][index] >= DEPTH_UM
        ms = TICK*sum(s[index] >= DEPTH_UM for s in samples[:tick])
        draw.ellipse((x, y-8, x+16, y+8), fill=color if active else BG, outline=color, width=2)
        label(draw, (x+26, y), key, 19, INK, True, "lm")
        label(draw, (x+48, y), name, 18, color, anchor="lm")
        draw.line((left, y+16, right, y+16), LINE)
        for k in range(left, right-4, 9):
            draw.line((k, y-4, k+4, y-4), "#50616e")
        points = [(left+round(i*scale), y+16-round(s[index]*.004)) for i, s in enumerate(samples[:tick+1])]
        if len(points) > 1:
            draw.line(points, color, 3)
        xx, yy = points[-1]
        draw.ellipse((xx-3, yy-3, xx+3, yy+3), fill=color)
        label(draw, (x+WIDTH, y), f"{ms} ms", 18, color if ms else SUB, True, "rm")
    for i in range(0, end, 1000//TICK):
        if (end-i)*TICK >= 620:
            label(draw, (left+round(i*scale), 1004), str(i*TICK//1000), 16, SUB, anchor="mt")
    label(draw, (right, 1004), f"{end*TICK/1000:g} s", 16, SUB, anchor="mt")


def frame(row, decisions, frames, now, end, chapter):
    image = Image.new("RGB", SIZE, BG)
    draw = ImageDraw.Draw(image)
    case, first = row["case"], decisions[0][0]
    order = "Reversed" if first["reverse"] else "Forward"
    label(draw, (44, 32), f"RCL    /    X5    +    MuJoCo     ·     Head camera     ·     {case['seed']}     ·     {order} menu"
          f"     ·     {chapter}", 21, LIGHT)
    label(draw, (1812, 32), f"Simulation    {now*TICK:4d} ms", 21, INK, True, "rt")
    sentence = q.task(case, "en", first["intent"])
    label(draw, (44, 76), sentence, min(35, int(35*1740/font(35).getlength(sentence))), INK)
    for j, (answer, mark) in enumerate(decisions):
        x = 44+j*596
        if j:
            draw.line((x-10, 147, x-10, 1022), "#27394a")
        code = answer["code"]
        samples = row["branches"][code]["samples"]
        stop = len(samples)-1
        t = min(now, stop)
        draw.line((x, 147, x+WIDTH, 147), LINE, width=2)
        label(draw, (x, 171), f"0{j+1}    {TITLES[answer['mode']]}", 25, INK)
        if now >= stop:
            label(draw, (x+WIDTH, 172), MARKS[mark], 22,
                  LIGHT if mark == "correct" else ALERT, anchor="rt")
        with Image.open(BytesIO(frames[code][t][0])) as view:
            require(view.size == (640, 400), "Camera dimensions changed")
            image.paste(view.resize((WIDTH, 360), Image.Resampling.LANCZOS), (x, 222))
        label(draw, (x, 609), "RUA", 18, LIGHT)
        source = answer["reply"]["raw"].strip()
        label(draw, (x+64, 606), source, min(23, int(23*510/font(23, True).getlength(source))), INK, True)
        phase = "Ended" if now >= stop else "Running"
        label(draw, (x, 665), f"{phase}    {t*TICK} ms", 18, SUB)
        active = [name.capitalize() for depth, name in zip(samples[t][:4], case["colors"], strict=True)
                  if depth >= DEPTH_UM]
        state = "Down    " + " + ".join(active) if active else "All released"
        color = COLORS[active[0].lower()] if len(active) == 1 else LIGHT if active else SUB
        label(draw, (x+WIDTH, 663), state, 21, color, anchor="rt")
        timeline(draw, x, case["colors"], samples, t, end)
    return image


def render(row, requests, out, preview):
    groups = list(trials(row, requests))
    if preview:
        out.mkdir(exist_ok=True, parents=True)
    else:
        require(not out.exists(), "Output already exists")
        writer = imageio_ffmpeg.write_frames(str(out), SIZE, fps=FPS, codec="libx264", quality=8,
                                            output_params=["-threads", "3", "-movflags", "+faststart"])
        writer.send(None)
    cache = {}
    try:
        for i, group in enumerate(groups, 1):
            for answer, _ in group:
                if answer["code"] not in cache:
                    cache[answer["code"]] = capture(row, answer, head_only=True)
            end = max(max(cache[a["code"]]) for a, _ in group)
            times = [0, 300, end] if preview else range(0, end+1, WINDOW//TICK)
            print(i, end*TICK, [mark for _, mark in group], flush=True)
            for tick in times:
                image = frame(row, group, cache, tick, end, f"Trial {i} of {len(groups)}")
                if preview:
                    image.save(out/f"trial-{i}-{tick}.png")
                else:
                    pixels = image.tobytes()
                    for _ in range(FPS if tick == end else 1):
                        writer.send(pixels)
    finally:
        if not preview:
            writer.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--seed", type=int, default=64603, choices=(*n.DEV, *n.TEST))
    parser.add_argument("--intents", nargs="+", choices=q.INTENTS, default=["right_first", "together"])
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    seeds, split = (n.DEV, "dev") if args.seed in n.DEV else (n.TEST, "test")
    rows = list(read(args.archive or q.ROOT/f"names-{split}.jsonl.gz"))
    require([r["case"]["seed"] for r in rows] == list(seeds), "Changed set of switch trials")
    render(rows[seeds.index(args.seed)], [(i, rev) for i in args.intents for rev in (False, True)],
           args.out, args.preview)


if __name__ == "__main__":
    main()
