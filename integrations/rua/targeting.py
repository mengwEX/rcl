"""A fresh paired test of named-point and offset guidance on humanoid observations."""

import argparse
import hashlib
import io
import os
import random
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from rcl.compact import COMPACT, catalog
from rcl.conformance import check_tree
from rcl.session import Session

from .operator import BUDGET, MODEL, REVISION, Operator
from .report import HERE, read, require, table
from .rsi import fingerprint, read_json, save, save_rows
from .vision import messages

SEEDS = range(6600, 6696)
GUIDES = ("plain", "targeting")
KINDS = ("track", "reach", "offset", "move", "xyz", "pair")


def case(seed):
    require(seed in SEEDS, "Unknown targeting case")
    i = seed-SEEDS.start
    scene = "reach" if i < 48 else "push"
    kind, zh, variant = KINDS[(i//8) % 6], i % 2, (i//2) % 4
    rng = random.Random(seed-zh)
    obj = "box" if scene == "push" and variant % 2 else "goal"
    duration = (0, 1800, 5000, 10000)[variant]
    if kind == "track":
        duration = (3000, 6500, 8500, 10000)[variant]
    if kind == "pair":
        duration = (1000, 1500, 3000, 5000)[variant]
    seconds = f"{duration/1000:g}"
    ms = f",{duration}ms" if duration else ""
    mm = rng.sample([12, 17, 22, 27, 32, 37], 3)
    dx, dy, dz = [n * rng.choice((-1, 1)) for n in mm]
    delta = f"{dx},{dy},{dz}"
    reach = f"left.hand.reach({obj}{ms})"
    offset = f"left.hand.offset_mm({obj},{delta}{ms})"
    point = f"the point named {obj}"
    zpoint = f"名为 {obj} 的点"
    if kind == "track":
        en, cn, ref = (f"Keep tracking {point} with your left hand for this batch",
                       f"这一批用左手持续跟踪{zpoint}", reach)
    elif kind == "reach":
        en, cn, ref = f"Bring your left hand to {point}", f"把左手移到{zpoint}", reach
    elif kind == "move":
        direction, name = (("up", "上"), ("left", "左"), ("forward", "前"), ("right", "右"))[variant]
        en = f"Move your left hand {mm[0]} mm {direction} in the body frame"
        cn = f"按身体坐标系，把左手向{name}移 {mm[0]} 毫米"
        ref = f"left.hand.move_mm({direction},{mm[0]}{ms})"
    elif kind == "xyz":
        xyz = f"{550+dx},{dy},{1000+dz}"
        en = f"Move your left hand to world XYZ ({xyz}) in mm"
        cn = f"将左手移至世界坐标 ({xyz})，单位为毫米"
        ref = f"left.hand.reach_mm({xyz}{ms})"
    else:
        en = f"Place your left hand at {point} plus world XYZ displacement ({delta}) mm"
        cn = f"左手移到{zpoint}加上世界坐标系 XYZ 偏移 ({delta}) 毫米的位置"
        ref = offset
        if kind == "pair":
            en = f"First reach {point} with your left hand. Then "+en[0].lower()+en[1:]
            cn = f"先用左手到达{zpoint}。然后"+cn
            ref = reach+"\n"+offset
    if duration:
        en += (f". Use {seconds} seconds per action" if kind == "pair" else f". Use {seconds} seconds")
        cn += (f"。每个动作都用 {seconds} 秒" if kind == "pair" else f"。用时 {seconds} 秒")
    return dict(scene=scene, kind=kind, language="zh" if zh else "en", text=cn+"。" if zh else en+".", reference=ref)


@dataclass(frozen=True)
class Study:
    name: str
    seeds: range
    guides: tuple
    case: Callable


ORIGINAL = Study("targeting", SEEDS, GUIDES, case)


def prompt(view, image, guide):
    tree = view["tree"]
    return messages(tree, catalog(tree), view["instruction"], image, guide=guide)


def prompt_id(chat):
    return fingerprint([chat[0]["content"][0]["text"], chat[1]["content"][1]["text"]])


def environment(task):
    return task["scene"], task.get("robot", "h1hand")


def prepare(folder, study=ORIGINAL):
    from PIL import Image

    from rcl.sim import Humanoid
    from rcl.sim.camera import capture
    folder.mkdir(parents=True, exist_ok=False)
    groups = {}
    for seed in study.seeds:
        groups.setdefault(environment(study.case(seed)), []).append(seed)
    for (scene, robot), seeds in groups.items():
        with Humanoid(scene, robot, seeds[0], compensate=True) as sim:
            for seed in seeds:
                task = study.case(seed)
                sim.reset(seed)
                tree = sim.observe()
                check_tree(tree)
                check = sim.check(tree["snapshot"], task["reference"], syntax=COMPACT)
                require(check["status"] == "valid", f"Invalid reference {seed} {check}")
                data = capture(sim)
                require(sim.observe() == tree, "Rendering changed state")
                rgb = Image.open(io.BytesIO(data)).convert("RGB")
                (folder/f"{seed}.png").write_bytes(data)
                view = dict(tree=tree, instruction=task["text"], rgb=hashlib.sha256(rgb.tobytes()).hexdigest())
                save(folder/f"{seed}.json", view)
    print("Prepared", len(study.seeds), "first observations and validated every independent reference")


def validate(item, view, study=ORIGINAL):
    require(item["model"] == MODEL and item["revision"] == REVISION, "Unexpected checkpoint")
    require(item["view"] == fingerprint(view) and item["answers"].keys() == set(study.guides), "Unpaired record")
    for guide in study.guides:
        answer = item["answers"][guide]
        require(answer["prompt"] == prompt_id(prompt(view, None, guide)), "Prompt changed")
        require(isinstance(answer["raw"], str) and 0 < answer["output_tokens"] <= BUDGET
                and answer["input_tokens"] > 0 and answer["seconds"] >= 0, "Invalid generation")


def generate(folder, model, resume, study=ORIGINAL):
    from PIL import Image
    output = folder/"responses"
    output.mkdir(exist_ok=resume)
    first = 0
    for i, seed in enumerate(study.seeds):
        if (output/f"{seed}.json").exists():
            require(first == i, "Non-contiguous partial run")
            validate(read_json(output/f"{seed}.json"), read_json(folder/f"{seed}.json"), study)
            first += 1
    if first == len(study.seeds):
        return
    agent = Operator(model)
    for i, seed in enumerate(study.seeds[first:], first):
        view = read_json(folder/f"{seed}.json")
        rgb = Image.open(folder/f"{seed}.png").convert("RGB")
        require(hashlib.sha256(rgb.tobytes()).hexdigest() == view["rgb"], "Unexpected camera pixels")
        answers = {}
        if len(study.guides) == 2:
            order = study.guides if (i+i//2) % 2 else reversed(study.guides)
        else:
            n = i % len(study.guides)
            order = study.guides[n:]+study.guides[:n]
        for guide in order:
            chat = prompt(view, rgb, guide)
            answers[guide] = dict(prompt=prompt_id(chat), **asdict(agent.generate(chat)))
        item = dict(model=MODEL, revision=REVISION, view=fingerprint(view), answers=answers)
        validate(item, view, study)
        save(output/f"{seed}.json", item)
        if (i+1) % 8 == 0:
            print(i+1, "observations scored by all guides", flush=True)


def compare(host, text, ref):
    snap = host.observe()["snapshot"]
    return host.compare(snap, text, ref, syntax=COMPACT)


def measure(arg):
    study, chunk = arg
    from rcl.sim import Humanoid
    scene, robot = environment(study.case(chunk[0]["seed"]))
    with Humanoid(scene, robot, chunk[0]["seed"], compensate=True) as sim:
        for row in chunk:
            seed, view = row["seed"], row["view"]
            row["runs"] = {}
            for guide in study.guides:
                sim.reset(seed)
                tree = sim.observe()
                require(dict(tree, snapshot=view["tree"]["snapshot"]) == view["tree"], "Different initial state")
                text = row["generation"]["answers"][guide]["raw"]
                plan = compare(sim, text, study.case(seed)["reference"])
                result = dict(plan=plan)
                if plan["status"] == "match":
                    receipt = sim.run(guide, tree["snapshot"], text, syntax=COMPACT)
                    result["receipt"] = {k: v for k, v in receipt.items() if k not in ("before", "after")}
                else:
                    require(sim.episode.ticks == 0 and sim.observe() == tree, "Blocked motion advanced time")
                row["runs"][guide] = result
    return chunk


def simulate(rows, workers, study=ORIGINAL):
    chunks = [rows[i:i+8] for i in range(0, len(rows), 8)]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return [row for batch in pool.map(measure, [(study, chunk) for chunk in chunks]) for row in batch]


def matched(run):
    return run["plan"]["status"] == "match"


def completed(run):
    return matched(run) and run["receipt"]["status"] == "succeeded"


def audit_row(row, study=ORIGINAL):
    task = study.case(row["seed"])
    view = row["view"]
    validate(row["generation"], view, study)
    tree = view["tree"]
    check_tree(tree)
    scene, robot = environment(task)
    require(tree["robot"] == f"{robot}-{scene}-v0" and tree["scene"]["tick"] == 0
            and task["text"] == view["instruction"], "Unexpected environment or prompt")
    require(len(bytes.fromhex(view["rgb"])) == 32 and row["runs"].keys() == set(study.guides), "Incomplete pair")
    host = Session()
    host._bind(tree)
    ref = task["reference"]
    require(compare(host, ref, ref)["status"] == "match", "Unusable independent reference")
    for guide in study.guides:
        raw = row["generation"]["answers"][guide]["raw"]
        run = row["runs"][guide]
        require(compare(host, raw, ref) == run["plan"], "Different plan check")
        require(("receipt" in run) == matched(run), "Dispatch decision changed")
        if matched(run):
            receipt = run["receipt"]
            stats = receipt["episode"]
            require(stats["seed"] == row["seed"] and stats["task"] == task["scene"]
                    and stats["ticks"]*20 == receipt["elapsed_ms"] <= run["plan"]["planned_ms"]
                    and receipt["request_id"] == guide and receipt["reports"], "Receipt mismatch")
            if completed(run):
                require(receipt["elapsed_ms"] == run["plan"]["planned_ms"] and
                        len(receipt["reports"]) == len(ref.splitlines()) and
                        all(r["status"] == "succeeded" and r["error"] <= r["tolerance"]
                            for r in receipt["reports"]), "No measured motion success")


def summarize(rows, study=ORIGINAL):
    require([r["seed"] for r in rows] == list(study.seeds), "Incomplete test")
    for row in rows:
        audit_row(row, study)
    stats = []
    for label in ("all", "zh", "en", "reach_scene", "push_scene", *KINDS):
        def included(row):
            task = study.case(row["seed"])
            return label in ("all", task["language"], task["scene"]+"_scene", task["kind"])
        selected = list(filter(included, rows))
        for guide in study.guides:
            answers = [r["generation"]["answers"][guide] for r in selected]
            runs = [r["runs"][guide] for r in selected]
            stats.append(dict(group=label, guide=guide, n=len(runs),
                              valid=sum(r["plan"]["status"] != "rejected" for r in runs),
                              match=sum(map(matched, runs)), motion=sum(map(completed, runs)),
                              input_tokens=sum(a["input_tokens"] for a in answers),
                              output_tokens=sum(a["output_tokens"] for a in answers)))
    base, cand = stats[:2]

    def changes(metric):
        def hits(g):
            return {r["seed"] for r in rows if metric(r["runs"][g])}
        a, b = map(hits, study.guides)
        return dict(gained=sorted(b-a), lost=sorted(a-b))
    plans, actions = changes(matched), changes(completed)
    cost_ok = (cand["input_tokens"] <= base["input_tokens"] + 128*len(rows)
               and cand["output_tokens"]*100 <= base["output_tokens"]*105)
    recommend = (len(plans["gained"]) >= 4 and not plans["lost"] and bool(actions["gained"])
                 and not actions["lost"] and cost_ok)
    return table(stats), dict(plans=plans, motions=actions, cost_ok=cost_ok, recommend=bool(recommend))


def main(study=ORIGINAL, score=summarize):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("prepare", "generate", "score", "audit", "replay"))
    p.add_argument("--folder", type=Path, default=Path("runs")/study.name)
    p.add_argument("--root", type=Path, default=HERE)
    p.add_argument("--model", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--workers", type=int, default=4)
    args = p.parse_args()
    folder = args.folder
    os.environ.setdefault("MUJOCO_GL", "egl")
    if args.mode == "prepare":
        return prepare(folder, study)
    if args.mode == "generate":
        return generate(folder, args.model, args.resume, study)
    archive = args.root/f"{study.name}.jsonl.gz"
    csv = args.root/f"{study.name}.csv"
    decision = args.root/f"{study.name}.json"
    if args.mode == "score":
        rows = [dict(seed=s, view=read_json(folder/f"{s}.json"),
                     generation=read_json(folder/"responses"/f"{s}.json")) for s in study.seeds]
        rows = simulate(rows, args.workers, study)
        stats, ledger = score(rows, study)
        args.root.mkdir(parents=True, exist_ok=True)
        save_rows(archive, rows)
        with csv.open("x", encoding="utf-8") as f:
            f.write(stats)
        save(decision, ledger)
    else:
        rows = list(read(archive))
        stats, ledger = score(rows, study)
        require(csv.read_text(encoding="utf-8") == stats and read_json(decision) == ledger, "Summary drift")
        if args.mode == "replay":
            require(simulate(rows, args.workers, study) == rows, "Replay diverged")
    print(stats, ledger)


if __name__ == "__main__":
    main()
