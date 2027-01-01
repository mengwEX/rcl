"""Replay one archived RUA change of plan with two views of the actual MuJoCo state."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

import imageio_ffmpeg
import mujoco
from PIL import Image, ImageDraw

from benchmarks.render import font, label
from benchmarks.walking import equal, read, require
from rcl.sim.backend import create

from . import walking as w

SIZE = (1440, 896)
FPS, END, FIRST, SWITCH = 25, 560, 60, 310
BG, TEXT, QUIET, RULE = "#101a26", "#f4f8fb", "#adc3d3", "#375264"
MINT, PEACH, ORANGE = "#5de5c6", "#f1ba7e", "#ff9b78"


def lens(azimuth, elevation, distance, height, x):
    view = mujoco.MjvCamera()
    mujoco.mjv_defaultCamera(view)
    view.lookat[:] = (x, 0, height)
    view.azimuth, view.elevation, view.distance = azimuth, elevation, distance
    return view


def capture(folder, row, choice, preview=False):
    """Sample the existing physics. The two additional views never enter the operator's context."""
    case = row["case"]
    seed = case["seed"]
    code = choice["code"]
    sign = 1 if case["side"] == "left" else -1
    views = (lens(180+sign*45, -9, 2.12, .68, .05), lens(180+sign*58, -14, .89, .18, .04))
    samples = {}
    keep = (FIRST, w.CHANGE_TICK, SWITCH, 430, END)
    with create("g1", "stand") as env:
        # Use a separate capture context for the replay. The verification below
        # also re-renders the two RGB inputs at the operator's original resolution.
        def tick(driver):
            t = driver.episode.ticks
            samples[t] = driver.sample_feet()
            if t % 2 or (preview and t not in keep):
                return
            for i, view in enumerate(views):
                renderer.update_scene(driver.u.data, camera=view)
                Image.fromarray(renderer.render()).save(folder / f"{t}-{i}.png", compress_level=1)

        model = env.unwrapped.model
        settings, quality = model.vis.global_, model.vis.quality
        original = (settings.offwidth, settings.offheight, quality.offsamples, quality.shadowsize)
        try:
            settings.offwidth, settings.offheight = 704, 576
            quality.offsamples, quality.shadowsize = 2, 1024
            with mujoco.Renderer(model, width=704, height=576) as renderer:
                host, stand, change = w.setup(env, seed, hook=tick)
                require(w.rgb_digest(w.image(host.driver)) == row["rgb"][0], "Different initial view")
                start = w.prefix(host, stand, change, row["opening"]["code"])
                require(equal(start, row["start"]), "Changed first step")
                require(w.rgb_digest(w.image(host.driver)) == row["rgb"][1], "Different second view")
                require(equal(w.continuation(host, code, hook=tick), row["executions"][code]),
                        "Changed response to the new instruction")
        finally:
            settings.offwidth, settings.offheight, quality.offsamples, quality.shadowsize = original
    require(sorted(samples) == list(range(1, END+1)), "Incomplete episode")
    return samples, keep if preview else range(2, END+1, 2)


def support(sample):
    return " + ".join(s.upper() for s in w.FEET if sample[s+"_contact"]) or "NONE"


def plot(pen, samples, tick):
    x0, x1, y0 = 748, 1376, 645
    def x(i):
        return round(x0+(x1-x0)*i/END)

    label(pen, (702, 510), "ANKLE HEIGHT CHANGE", 18, QUIET, True)
    for mm in (0, 15, 30):
        y = y0-mm*2.65
        pen.line((x0, y, x1, y), RULE)
        label(pen, (x0-12, y), str(mm), 16, QUIET, True, "rm")
    for index, side in enumerate(w.FEET):
        color = (MINT, PEACH)[index]
        axis = side+"_m"
        base = samples[FIRST][axis][2]

        def delta(i, axis=axis, base=base):
            return (samples[i][axis][2]-base)*1000

        value = f"{round(delta(tick), 1)+0.:5.1f}" if tick >= FIRST else "    —"
        label(pen, (1032+index*191, 510), f"{side.upper():5s} {value} mm", 18, color, True)
        if tick > FIRST:
            curve = [(x(i), round(y0-2.65*delta(i))) for i in range(FIRST, tick+1)]
            pen.line(curve, color, 3, joint="curve")
            u, v = curve[-1]
            pen.ellipse((u-4, v-4, u+4, v+4), color)
    for t, caption in ((FIRST, "1.2 s"), (w.CHANGE_TICK, "3.6 s"), (SWITCH, "6.2 s"), (END, "11.2 s")):
        active = tick >= t
        tint = ORANGE if t == w.CHANGE_TICK and active else TEXT if active else QUIET
        pen.line((x(t), 552, x(t), y0+6), tint if active and t == w.CHANGE_TICK else RULE)
        label(pen, (x(t), y0+16), caption, 16, tint, True, "mt")
    pen.line((x(tick), 546, x(tick), y0+6), TEXT, 2)

def frame(folder, row, choice, samples, t):
    pic = Image.new("RGB", SIZE, BG)
    p = ImageDraw.Draw(pic)
    case = row["case"]
    tick = t/50
    active = t >= FIRST
    changed = t >= w.CHANGE_TICK
    next_action = t >= SWITCH
    label(p, (40, 27), "G1   /   RCL   •   RUA", 21, MINT, True)
    label(p, (1400, 27), f"SIM   {tick:5.2f} s   /   11.20 s", 21, TEXT, True, "rt")
    message = w.instruction(dict(case, language="en"), choice["change"] if changed else None)
    label(p, (40, 65), message, 31, TEXT)
    for i, box, at in ((0, (38, 0, 666, 576), (40, 120)), (1, (3, 142, 701, 498), (702, 120))):
        with Image.open(folder / f"{t}-{i}.png") as image:
            pic.paste(image.crop(box), at)
    for x, y, text in ((60, 140, f"SEED  {case['seed']}"), (722, 140, "CONTACT   "+support(samples[t]))):
        p.rounded_rectangle((x-6, y-5, x+font(17, True).getlength(text)+10, y+24), 5, BG)
        label(p, (x+2, y+1), text, 17, TEXT, True)
    plot(p, samples, t)
    p.line((40, 717, 1400, 717), RULE)
    first, tail = row["opening"]["code"].splitlines()
    state = ("Standing" if not active else "First step" if not changed else
             "Finish the current step" if not next_action else "Revised program" if t < END else "Complete")
    label(p, (40, 746), state, 28, ORANGE if changed and not next_action else MINT)
    note = ("Stabilizing for 1.2 s" if not active else "Two steps requested" if not changed else
            f"{(SWITCH-t)/50:.2f} s until control returns" if not next_action else
            f"First landing error   {landing_error(row):.2f} mm")
    if t == END and choice["code"] != w.WAIT:
        end = row["executions"][choice["code"]]["item"]["receipt"]["reports"][0]["error"]
        note = f"Landing errors   {landing_error(row):.2f} mm   /   {1000*end:.2f} mm"
    label(p, (40, 800), note, 20, QUIET)
    label(p, (40, 848), "MuJoCo    /    50 Hz    /    25 fps", 17, QUIET, True)
    lines = [("DONE" if next_action else "STEP 1", first, QUIET if next_action else TEXT),
             ("CANCELLED" if next_action else "ON HOLD" if changed else "QUEUED", tail, ORANGE if changed else QUIET)]
    if next_action:
        lines.append(("NEW", choice["code"], MINT))
    elif changed:
        lines.append(("REVISION", "Wait for both feet to settle", TEXT))
    for i, (key, source, color) in enumerate(lines):
        y = 744+45*i
        label(p, (702, y), key, 18, color, True)
        label(p, (862, y), source, 22, color, True)
    return pic


def landing_error(row):
    report, = row["start"]["pair"]["receipt"]["reports"]
    return 1000*report["error"]


def compare(row, records, tick):
    """Two real replies to one instruction. Positive X is forward in this scene."""
    case = row["case"]
    pic = Image.new("RGB", SIZE, BG)
    p = ImageDraw.Draw(pic)
    label(p, (40, 27), f"G1   /   RCL   •   SAME START   /   {case['seed']}", 21, MINT, True)
    label(p, (1400, 27), f"SIM   {tick/50:5.2f} s   /   11.20 s", 21, TEXT, True, "rt")
    changed = tick >= w.CHANGE_TICK
    message = w.instruction(dict(case, language="en"), "return" if changed else None)
    label(p, (40, 65), message, 31, TEXT)
    for j, (folder, samples, decision, correct) in enumerate(records):
        x = 40+696*j
        side = case["side"]
        label(p, (x, 132), ("Full foot path", "Same or other foot")[j], 24, TEXT)
        label(p, (x+664, 135), "REVERSED MENU", 17, QUIET, True, "rt")
        # Match scale and field of view on both sides of the cut.
        close = int(tick >= 140)
        with Image.open(folder / f"{tick}-{close}.png") as image:
            pic.paste(image.crop((20, 22+20*close, 684, 554+20*close)), (x, 180))
        if tick < FIRST:
            status, answer, color = "Standing", "body.stand()", QUIET
        elif tick < SWITCH:
            status = "Finishing the first step" if changed else "Moving the "+side+" foot"
            answer = row["opening"]["code"].splitlines()[0]
            color = ORANGE if changed else TEXT
        else:
            status = "Return step" if correct else "Wrong continuation"
            answer = decision["reply"]["raw"].strip()
            color = MINT if correct else ORANGE
        label(p, (x, 743), status, 23, color)
        label(p, (x, 787), answer, 24, TEXT, True)
        if tick >= FIRST:
            site = side+"_m"
            dx = (samples[tick][site][0]-samples[FIRST][site][0])*1000
            label(p, (x, 845), f"{side.upper()} ANKLE   /   WORLD X   {dx:+6.1f} mm from start", 18, QUIET, True)
        else:
            label(p, (x, 845), "Recording starting position", 18, QUIET, True)
    return pic


def render(row, assignment, path, preview=False, paired=False):
    scores = w.inspect(row, row["case"]["seed"])
    if paired:
        require(assignment[:2] == ("return", True), "Compare reversed return prompts")
        assignments = [("return", True, method) for method in w.METHODS]
        require({scores.get(a) for a in assignments} == {"correct", "other"},
                "Choose two completed responses with different outcomes")
    else:
        require(scores.get(assignment) == "correct", "Choose a verified response with a completed first step")
        assignments = [assignment]
    with TemporaryDirectory(prefix="rcl-step-") as tmp:
        records = []
        for key in assignments:
            choice, = [d for d in row["decisions"] if (d["change"], d["reverse"], d["method"]) == key]
            folder = Path(tmp)/key[2]
            folder.mkdir()
            samples, ticks = capture(folder, row, choice, preview)
            if records:
                require(all(records[0][1][i] == samples[i] for i in range(1, SWITCH+1)),
                        "Mismatched ankle measurements before the second command")
            records.append((folder, samples, choice, scores[key] == "correct"))

        def draw(tick):
            if paired:
                return compare(row, records, tick)
            folder, samples, choice, _ = records[0]
            return frame(folder, row, choice, samples, tick)

        if preview:
            path.mkdir(parents=True, exist_ok=True)
            for tick in ticks:
                draw(tick).save(path / f"step-{tick}.png")
            return
        require(not path.exists(), "Output already exists")
        out = imageio_ffmpeg.write_frames(str(path), SIZE, fps=FPS, codec="libx264", quality=8,
                                          output_params=["-threads", "3", "-movflags", "+faststart"])
        out.send(None)
        try:
            for tick in ticks:
                out.send(draw(tick).tobytes())
        finally:
            out.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--seed", required=True, type=int, choices=w.TEST)
    parser.add_argument("--method", choices=w.METHODS, default="paths")
    parser.add_argument("--change", choices=w.CHANGES, default="return")
    parser.add_argument("--reverse", action="store_true")
    parser.add_argument("--compare", action="store_true", help="Show both interfaces for a reversed return")
    parser.add_argument("--preview", action="store_true", help="Write five stills into the output directory")
    args = parser.parse_args()
    rows = list(read(w.ROOT / "changes-test.jsonl.gz"))
    require([r["case"]["seed"] for r in rows] == list(w.TEST), "Incomplete test archive")
    render(rows[w.TEST.index(args.seed)], (args.change, args.reverse, args.method), args.out, args.preview, args.compare)


if __name__ == "__main__":
    main()
