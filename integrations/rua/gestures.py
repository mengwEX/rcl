"""Ask once on H1Hand and measure identical gesture instructions on three humanoids."""

import argparse
import csv
import gzip
import hashlib
import json
import math
import os
import random
import re
import statistics
from dataclasses import asdict
from pathlib import Path

from rcl.compact import COMPACT, catalog

from .operator import MODEL, REVISION, Operator
from .report import HERE, read, require

SEEDS = range(1200, 1232)
CONDITIONS = (("h1hand", "compact"), ("g1", "compact"), ("g1", "copy_h1hand"),
              ("h1hand", "common"), ("g1", "common"), ("h1", "compact"))

ROLE = """Operate the humanoid in the photo. Return only a compact/0.4 program. Use exactly
the requested parts, values and order. Never return a header, code fence or explanation.
Only use the supplied capabilities. Separate sequential actions with dots or newlines.
Leave timing to the driver unless the instruction states a duration. An explicit duration
is an integer ending in ms. Distances in move_mm are bare millimetres, closure in curl_pct
is an absolute percentage from 0 to 100. Valid syntax examples, each for one operation:
body.stand(1200ms)
right.hand.move_mm(forward,50)
left.hand.index.curl_pct(30)
The permissible hand directions are forward, back, left, right, up, down."""


def request(seed):
    rng = random.Random(seed)
    side, finger = rng.choice(["left", "right"]), rng.choice(["index", "middle"])
    lift = rng.choice([55, 65, 75, 85, 95])
    percent = rng.choice([20, 35, 45, 60, 75, 90])
    if seed % 2:
        hand = {"left": "左手", "right": "右手"}[side]
        digit = {"index": "食指", "middle": "中指"}[finger]
        text = f"先站稳 2 秒，再把{hand}向上移动 {lift} 毫米，最后把{hand}{digit}弯曲到 {percent}%。"
    else:
        text = (f"Stabilize for 2 seconds. Then lift the {side} hand by {lift} mm. "
                f"Finally curl the {side} {finger} finger to {percent}%.")
    return dict(side=side, finger=finger, mm=lift, percent=percent, text=text)


def prepare(folder, seeds=SEEDS, request_fn=request):
    import mujoco
    from PIL import Image

    from rcl.sim import Humanoid
    folder.mkdir(exist_ok=True, parents=True)
    with Humanoid("stand", "h1hand", seeds.start) as sim:
        model = sim.u.model
        model.vis.quality.offsamples = 2
        model.vis.quality.shadowsize = 1024
        model.vis.global_.offwidth, model.vis.global_.offheight = 480, 480
        camera = mujoco.MjvCamera()
        mujoco.mjv_defaultCamera(camera)
        camera.lookat[:] = [0.1, 0, 0.92]
        camera.elevation, camera.azimuth, camera.distance = -8, 215, 2.72
        with mujoco.Renderer(model, width=480, height=480) as renderer:
            for seed in seeds:
                sim.reset(seed)
                tree = sim.observe()
                calls = catalog(tree)["calls"]
                available = {k: c["ms"] for k, c in calls.items()}
                renderer.update_scene(sim.u.data, camera=camera)
                image = Image.fromarray(renderer.render())
                image.save(folder/f"{seed}.png")
                fields = dict(seed=seed, available=available, instruction=request_fn(seed)["text"],
                              rgb=hashlib.sha256(image.tobytes()).hexdigest())
                (folder/f"{seed}.json").write_text(json.dumps(fields, ensure_ascii=False)+"\n")
    print(f"Prepared {len(seeds)} camera and capability observations")


def generate(folder, model):
    from PIL import Image
    operator = Operator(model)
    for seed in SEEDS:
        out = folder / f"{seed}.response.json"
        if out.exists():
            raise FileExistsError(out)
        fields = json.loads((folder / f"{seed}.json").read_text())
        image = Image.open(folder/f"{seed}.png").convert("RGB")
        require(hashlib.sha256(image.tobytes()).hexdigest() == fields["rgb"], "Bad image")
        view = json.dumps(fields["available"], separators=(",", ":"))
        prompt = f"Available calls and default durations in ms: {view}\nInstruction: "+fields["instruction"]
        generation = operator.generate([
            {"role": "system", "content": [{"type": "text", "text": ROLE}]},
            {"role": "user", "content": [{"type": "image", "image": image},
                                          {"type": "text", "text": prompt}]}])
        out.write_text(json.dumps(dict(fields, generation=asdict(generation), model=MODEL,
                                       revision=REVISION), ensure_ascii=False)+"\n")
        print(seed, generation.output_tokens, generation.raw.replace("\n", " "), flush=True)


def matches(task, reports):
    if len(reports) != 3:
        return False
    stand, move, curl = [r["action"] for r in reports]
    hand = task["side"]+".hand"
    return ([r["step"] for r in reports] == [0, 1, 2] and stand["op"] == "stand" and stand["ms"] == 2000
            and move["op"] == "move" and move["target"] == hand and move["direction"] == task.get("direction", "up")
            and math.isclose(move["distance_m"]*1000, task["mm"], abs_tol=1e-7)
            and curl["op"] == "curl" and curl["target"] == hand+"."+task["finger"]
            and math.isclose(curl["fraction"]*100, task["percent"], abs_tol=1e-7))


def execute(sim, row, timing):
    seed = row["seed"]
    sim.reset(seed)
    tree = sim.observe()
    compact = row["generation"]["raw"]
    if timing == "compact":
        syntax, source = COMPACT, compact
    else:
        canonical = row["runs"][0]["check"].get("canonical")
        if canonical is None:
            return dict(robot=sim.robot, timing=timing, passed=False, status="no_source", elapsed_ms=0)
        syntax, source = "rcl", canonical
        if timing == "common":
            source = re.sub(r"(\.curl\([0-9.]+%,)[0-9]+ms\)", r"\g<1>2000ms)", source)
    checked = sim.check(tree["snapshot"], source, syntax=syntax)
    reply = sim.run("gesture", tree["snapshot"], source, syntax=syntax)
    aligned = matches(request(seed), reply["reports"])
    steps = []
    if reply["status"] == "succeeded":
        while sim.scene()["remaining_ms"]:
            duration = min(10000, sim.scene()["remaining_ms"])
            wait = f'rcl("humanoid/0.2").wait({duration}ms)'
            rest = sim.run(f"settle-{len(steps)}", sim.observe()["snapshot"], wait)
            steps.append(rest["elapsed_ms"])
            if rest["status"] != "succeeded":
                break
    episode = sim.episode.summary()
    passed = reply["status"] == "succeeded" and aligned and episode["passed"] is True
    return dict(robot=sim.robot, timing=timing, passed=passed, intent_matches=aligned,
                status=reply["status"], elapsed_ms=reply["elapsed_ms"], remaining_batches_ms=steps,
                source=source, syntax=syntax, check=checked, receipt=reply, episode=episode)


def score(rows):
    from rcl.sim import Humanoid
    for robot, timing in CONDITIONS:
        with Humanoid("stand", robot, SEEDS.start) as sim:
            for row in rows:
                row["runs"].append(execute(sim, row, timing))
        print(robot, timing, sum(r["runs"][-1]["passed"] for r in rows), "of", len(rows), flush=True)
    return rows


def summary(rows):
    for i, (robot, timing) in enumerate(CONDITIONS):
        results = [row["runs"][i] for row in rows]
        valid = [r for r in results if r["status"] == "succeeded"]
        yield dict(robot=robot, timing=timing, trials=len(rows),
                   passed=sum(r["passed"] for r in results),
                   english=sum(r["passed"] for r in results[::2]),
                   chinese=sum(r["passed"] for r in results[1::2]),
                   motion_ok=len(valid), zero_motion=sum(r["elapsed_ms"] == 0 for r in results),
                   mean_ms=round(statistics.mean(r["elapsed_ms"] for r in valid), 2) if valid else "")


def main():
    os.environ.setdefault("MUJOCO_GL", "egl")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation", choices=["prepare", "generate", "score", "replay"])
    p.add_argument("--folder", type=Path, default=Path("runs/gestures"))
    p.add_argument("--model", type=Path)
    p.add_argument("--root", type=Path, default=HERE)
    args = p.parse_args()
    if args.operation == "prepare":
        return prepare(args.folder)
    if args.operation == "generate":
        return generate(args.folder, args.model)
    out = args.root / "gestures.jsonl.gz"
    if args.operation == "score":
        rows = [json.loads((args.folder/f"{seed}.response.json").read_text()) for seed in SEEDS]
    else:
        rows = list(read(out))
    require([r["seed"] for r in rows] == list(SEEDS), "Missing gesture")
    prior = [row.get("runs", []) for row in rows]
    for r in rows:
        require(r["instruction"] == request(r["seed"])["text"], "Unexpected instruction")
        r["runs"] = []
    score(rows)
    if args.operation == "replay":
        for old, row in zip(prior, rows):
            for original, current in zip(old, row["runs"], strict=True):
                for value in (original, current):
                    for key in ("before", "after"):
                        value.get("receipt", {}).pop(key, None)
                require(original == current, f"Gesture replay changed on {row['seed']}")
        print("All gesture results reproduced")
        return
    args.root.mkdir(parents=True, exist_ok=True)
    with gzip.GzipFile(filename=str(out), mode="xb", mtime=0) as f:
        for row in rows:
            f.write((json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":"))+"\n").encode())
    data = list(summary(rows))
    with (args.root / "gestures.csv").open("x", newline="") as f:
        w = csv.DictWriter(f, fieldnames=data[0], lineterminator="\n")
        w.writeheader()
        w.writerows(data)


if __name__ == "__main__":
    main()
