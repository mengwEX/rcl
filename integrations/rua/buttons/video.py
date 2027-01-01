"""Render a verified RUA switch decision with two cameras and the 250 Hz contact trace."""

import argparse
from contextlib import closing
from io import BytesIO
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw

from benchmarks.render import font, label
from benchmarks.walking import equal, read, require

from . import requests as q
from .device import Station
from .spec import DEPTH_UM, KEYS, TICK, WINDOW

SIZE = (1408, 944)
FPS = 1000//WINDOW
BG, INK, SUB, LINE = "#101923", "#f3f7fc", "#acbfce", "#344859"
LIGHT, ALERT = "#5de5c6", "#ff9b78"
COLORS = {"red": "#ff806d", "blue": "#76adff", "green": "#5dd9a2", "yellow": "#ffd261"}


def select(row, mode, reverse, intents):
    """Use one menu in one order. Do not switch the operator or replace a wrong source."""
    marks, _ = q.inspect(row, row["case"]["seed"])
    for intent in intents:
        query = ("en", intent, reverse, mode)
        answer, = [item for item in row["answers"]
                   if tuple(item[k] for k in ("language", "intent", "reverse", "mode")) == query]
        require(answer["code"] in row["branches"], "A rejected answer has no motion to render")
        yield answer, marks[query]


def capture(row, answer, preview=False, *, head_only=False):
    """Reconstruct the observed frame, then compare every joint and sensor sample."""
    frames = {}
    case, code = row["case"], answer["code"]
    result = row["branches"][code]
    end = len(result["samples"])-1
    times = {0, 300, 360, end}
    times.update(i for i in range(0, end, WINDOW//TICK)
                 if i > end//2 and any(v >= DEPTH_UM for v in result["samples"][i][:4]))

    def save(station):
        if not preview or station.tick in times:
            frames[station.tick] = (station.rgb(), None if head_only else station.rgb("edge"))

    with closing(Station(capture=save, register="reading" in row)) as station:
        host = q.reset(station, case)
        tree = host.observe()
        q.choices(tree, case["seed"]).preflight(host)
        require(equal(q.opening(host), row["before"]), "Initial state changed")
        if "reading" in row:
            require(equal(row["reading"], station.registration), "Color readings changed")
        save(station)
        require(q.rgb_digest(frames[0][0]) == row["rgb_sha256"], "Observed frame changed")
        repeat = q.c.execute(station, host, code, request_id="button")
        require(q.c.same_replay(result, repeat), "Recorded action or sensor data changed")
        require(station.tick == end and (preview or len(frames) == len(result["joints"])),
                "Incomplete video capture")
    return frames


def readings(draw, case, samples, tick):
    start, end, total = 244, 1002, len(samples)-1
    label(draw, (48, 634), "SWITCH TRAVEL", 18, SUB)
    label(draw, (start, 634), "4 ms per sample    /    dashed line at 5 mm", 17, SUB)
    label(draw, (1134, 634), "Depth", 17, SUB, anchor="rt")
    label(draw, (1245, 634), "Load", 17, SUB, anchor="rt")
    label(draw, (1360, 634), "Active", 17, SUB, anchor="rt")

    def x(i):
        return start+round((end-start)*i/total)

    draw.line((48, 663, 1360, 663), LINE)
    for i, (key, name) in enumerate(zip(KEYS, case["colors"], strict=True)):
        y, color = 699+i*55, COLORS[name]
        depth, load = samples[tick][i]/1000, samples[tick][4+i]/1000
        active = sum(s[i] >= DEPTH_UM for s in samples[:tick])*TICK
        draw.ellipse((48, y-9, 66, y+9), fill=color if samples[tick][i] >= DEPTH_UM else BG,
                     outline=color, width=3)
        label(draw, (84, y), key, 23, INK, True, "lm")
        label(draw, (118, y), name.capitalize(), 19, color, anchor="lm")
        draw.line((start, y+17, end, y+17), LINE)
        for xpos in range(start, end-5, 12):
            draw.line((xpos, y+2, xpos+5, y+2), "#526d7b")
        path = [(x(k), y+17-round(r[i]*.003)) for k, r in enumerate(samples[:tick+1])]
        if len(path) > 1:
            draw.line(path, fill=color, width=3)
        xp, yp = path[-1]
        draw.ellipse((xp-4, yp-4, xp+4, yp+4), fill=color)
        label(draw, (1134, y), f"{depth:.1f} mm", 18, INK, True, "rm")
        label(draw, (1245, y), f"{load:.2f} N", 18, INK, True, "rm")
        label(draw, (1360, y), f"{active} ms", 18, color if active else SUB, True, "rm")
    for k in range(0, total, 1000//TICK):
        if (total-k)*TICK >= 450:
            label(draw, (x(k), 899), f"{k*TICK//1000} s", 16, SUB, anchor="mt")
    label(draw, (end, 899), f"{total*TICK/1000:g} s", 16, SUB, anchor="mt")


def frame(row, answer, mark, tick, pair, chapter):
    im = Image.new("RGB", SIZE, BG)
    draw = ImageDraw.Draw(im)
    case = row["case"]
    data = row["branches"][answer["code"]]
    order = "reversed" if answer["reverse"] else "forward"
    label(draw, (48, 29), f"RCL   /   ARX X5    +    MuJoCo      {case['seed']}    ·    "
          f"{answer['mode']}    ·    {order} menu    /    {chapter}", 19, LIGHT)
    label(draw, (1360, 29), f"Simulation    {tick*TICK:4d} ms", 19, INK, True, "rt")
    text = q.task(case, "en", answer["intent"])
    size = min(31, int(1300/font(31).getlength(text)*31))
    label(draw, (48, 69), text, size, INK)
    label(draw, (48, 123), "01   Head camera", 18, SUB)
    label(draw, (688, 123), "a   b   c   d", 17, SUB, True, "rt")
    label(draw, (720, 123), "02   Opposite view", 18, SUB)
    label(draw, (1360, 123), "d   c   b   a", 17, SUB, True, "rt")
    for x, png in zip((48, 720), pair, strict=True):
        with Image.open(BytesIO(png)) as view:
            require(view.size == (640, 400), "Camera dimensions changed")
            im.paste(view, (x, 155))
    label(draw, (48, 580), answer["code"], 21, INK, True)
    if tick == len(data["samples"])-1:
        verdict = {"correct": "Match", "keys": "Wrong switches", "order": "Wrong order",
                   "duration": "Wrong duration"}.get(mark, "Miss  /  "+mark.replace("_", " "))
        label(draw, (1360, 580), verdict, 21, LIGHT if mark == "correct" else ALERT, anchor="rt")
    readings(draw, case, data["samples"], tick)
    return im


def render(row, args):
    decisions = list(select(row, args.mode, args.reverse, args.intents))
    if args.preview:
        args.out.mkdir(parents=True, exist_ok=True)
    else:
        require(not args.out.exists(), "Output already exists")
        writer = imageio_ffmpeg.write_frames(str(args.out), SIZE, fps=FPS, codec="libx264", quality=8,
                                            output_params=["-threads", "3", "-movflags", "+faststart"])
        writer.send(None)
    try:
        for i, (answer, mark) in enumerate(decisions, 1):
            frames = capture(row, answer, args.preview)
            chapter = f"Trial {i} of {len(decisions)}"
            for tick, pair in frames.items():
                picture = frame(row, answer, mark, tick, pair, chapter)
                if args.preview:
                    picture.save(args.out/f"trial-{i}-{tick}.png")
                else:
                    count = FPS if tick == max(frames) else 1
                    for _ in range(count):
                        writer.send(picture.tobytes())
    finally:
        if not args.preview:
            writer.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--seed", type=int, required=True, choices=q.TEST)
    parser.add_argument("--mode", choices=q.MODES, required=True)
    parser.add_argument("--reverse", action="store_true")
    parser.add_argument("--intents", nargs="+", choices=q.INTENTS, default=["together", "right_first"])
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    rows = list(read(q.ROOT/"requests-test.jsonl.gz"))
    require([r["case"]["seed"] for r in rows] == list(q.TEST), "Missing switch trials")
    render(rows[q.TEST.index(args.seed)], args)


if __name__ == "__main__":
    main()
