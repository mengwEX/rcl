"""One predeclared new test for a sealed development guide. No optimizer or updates on these cases."""

import argparse
import os
import random
from pathlib import Path

from .gestures import prepare
from .report import read, require, table
from .review import DIRECTIONS, ZH
from .rsi import (
    BASE,
    MODEL,
    REVISION,
    ROOT,
    dev_rounds,
    evaluate,
    fingerprint,
    infer,
    read_json,
    save,
    save_rows,
    simulate,
    stats,
    wording,
)

SEEDS = range(4800, 4992)
KINDS = ("hands", "fingers", "cross", "opposite", "three", "suffix", "prefix", "both")
ROBOTS = ("h1hand", "g1")
GUIDES = ("original", "selected")


def task(seed):
    """Build a paired serial and simultaneous request, possibly inside a longer program."""
    require(seed in SEEDS, "Expected a fresh instruction")
    i = seed-SEEDS.start
    kind = KINDS[(i//4) % len(KINDS)]
    direction, zh, parallel = i//32, i//2 % 2, i % 2
    rng = random.Random(seed-parallel)
    a = rng.randrange(2)
    b = 1-a
    mm = rng.sample([32, 42, 52, 62], 2)
    pct = rng.sample([22, 32, 42, 52, 62, 72], 3)
    arm = ("left", "right")
    label = ("左手", "右手")

    def move(hand, index):
        d = direction ^ index
        words = (f"{label[hand]}向{ZH[d]}移 {mm[index]} 毫米" if zh else
                 f"move your {arm[hand]} hand {DIRECTIONS[d]} {mm[index]} mm")
        return words, f"{arm[hand]}.hand.move_mm({DIRECTIONS[d]},{mm[index]})"

    def curl(hand, finger, index):
        zh_name = ("食指", "中指")[finger]
        digit = ("index", "middle")[finger]
        words = (f"{label[hand]}{zh_name}弯到 {pct[index]}%" if zh else
                 f"curl your {arm[hand]} {digit} finger to {pct[index]}%")
        return words, f"{arm[hand]}.hand.{digit}.curl_pct({pct[index]})"

    moves = [move(a, 0), move(b, 1)]
    actions = {
        "fingers": [curl(a, 1, 0), curl(a, 0, 1)],
        "cross": [curl(b, 1, 0), move(a, 0)],
        "opposite": [curl(b, 0, 0), curl(a, 1, 1)],
        "three": [curl(b, 1, 0), curl(a, 0, 1), curl(a, 1, 2)],
    }.get(kind, moves)
    before = [curl(a, 0, 0)] if kind in ("prefix", "both") else []
    after = [curl(b, 1, 1)] if kind in ("suffix", "both") else []
    calls = [c for _, c in actions]
    groups = ["parallel("+",".join(calls)+")"] if parallel else calls
    code = ".".join(["body.stand(2000ms)", *(x[1] for x in before), *groups, *(x[1] for x in after)])
    if zh:
        text = "先稳定站立 2 秒。"
        if before:
            text += "然后"+before[0][0]+"，完成后再继续。"
        text += ("以下动作请同时开始" if parallel else "以下动作请依次做完一个再做下一个")
        text += "，"+"，".join(w for w, _ in actions)+"。"
        if after:
            text += "等这些动作都结束，最后"+after[0][0]+"。"
    else:
        text = "Stand still for 2 seconds. "
        if before:
            text += "Then "+before[0][0]+". Wait until that is complete. "
        text += ("Start the following actions together. " if parallel else
                 "Finish each action before starting the next, in the order given. ")
        text += ", ".join(w for w, _ in actions).capitalize()+"."
        if after:
            text += " Only after these are all complete, "+after[0][0]+"."
    return dict(text=text, source=code, kind=kind, language="zh" if zh else "en",
                timing="together" if parallel else "serial")


def preflight():
    from rcl.compact import COMPACT
    from rcl.sim import Humanoid
    limits = {}
    for robot in ROBOTS:
        with Humanoid("stand", robot, SEEDS.start) as sim:
            snap = sim.observe()["snapshot"]
            times = []
            for seed in SEEDS:
                check = sim.check(snap, task(seed)["source"], syntax=COMPACT)
                require(check["status"] == "valid", f"Unsupported case {robot} {seed} {check}")
                times.append(check["planned_ms"])
        limits[robot] = [min(times), max(times)]
    return limits


def as_runs(views, answers, workers):
    references = [task(seed)["source"] for seed in SEEDS]
    by_robot = {}
    for robot in ROBOTS:
        by_robot[robot] = {}
        for guide in GUIDES:
            raw = [r[guide] for r in answers]
            by_robot[robot][guide] = simulate(views, raw, references, workers, robot)
            print(robot, guide, "measured", flush=True)
    return [dict(view=view, task=task(seed),
                 runs={robot: {k: by_robot[robot][k][i]["result"] for k in GUIDES} for robot in ROBOTS})
            for i, (view, seed) in enumerate(zip(views, SEEDS, strict=True))]


def summarize(rows, selected_sha):
    require([r["view"]["seed"] for r in rows] == list(SEEDS), "Missing or reordered confirmation cases")
    for row in rows:
        spec = task(row["view"]["seed"])
        require(row["task"] == spec and row["view"]["instruction"] == spec["text"], "Changed task")
        for guide in GUIDES:
            require(row["runs"]["h1hand"][guide]["generation"] == row["runs"]["g1"][guide]["generation"],
                    "Device transfer must use the exact original response")
    summary = dict(model=MODEL, revision=REVISION, selected_sha256=selected_sha, records_sha256=fingerprint(rows))
    detail = []
    for robot in ROBOTS:
        for subset in ("all", "serial", "together", "zh", "en", *KINDS):
            group = [r for r in rows if subset == "all" or
                     subset in (r["task"]["timing"], r["task"]["language"], r["task"]["kind"])]
            plans = [[dict(view=r["view"], result=r["runs"][robot][guide]) for r in group] for guide in GUIDES]
            comparison = evaluate(*plans, plans[0])
            old = stats(plans[0])
            new = comparison["stats"]
            detail.append(dict(robot=robot, subset=subset, cases=len(group), original=old["passed"],
                               selected=new["passed"], gained=len(comparison["gained"]), lost=len(comparison["lost"]),
                               input_original=old["input_tokens"], input_selected=new["input_tokens"],
                               output_original=old["output_tokens"], output_selected=new["output_tokens"]))
            if subset == "all":
                summary[robot] = dict(original=old, selected=new, gains=comparison["gained"], losses=comparison["lost"],
                                      within_budget=comparison["cost_ok"],
                                      gate=comparison["accept"] and len(comparison["gained"]) >= 4)
    summary["recommend"] = all(summary[robot]["gate"] for robot in ROBOTS)
    return summary, table(detail)


def confirm(args):
    frozen = dev_rounds(args)
    if args.wording:
        candidate = wording(args)
        roles = dict(original=BASE, selected=candidate["card"])
        eligible = candidate["accept"]
    else:
        roles = dict(original=BASE, selected=frozen["selected"])
        require(roles["original"] != roles["selected"], "No eligible new guide to test")
        eligible = True
    path = args.root/"confirmation.jsonl.gz"
    if args.operation == "run":
        require(not path.exists(), "Use a new folder, preserve existing measurements")
        preflight()
        if not args.resume:
            prepare(args.folder/"images", SEEDS, task)
        views = [read_json(args.folder/"images"/f"{s}.json") for s in SEEDS]
        answers = infer(args, "confirmation", roles, views)
        rows = as_runs(views, answers, args.workers)
        save_rows(path, rows)
    else:
        rows = list(read(path))
        if args.operation == "replay":
            views = [r["view"] for r in rows]
            raw = [{k: r["runs"]["h1hand"][k]["generation"] for k in GUIDES} for r in rows]
            require(rows == as_runs(views, raw, args.workers), "Confirmation replay changed")
    summary, csv = summarize(rows, fingerprint(roles["selected"]))
    summary["study"] = "wording" if args.wording else "examples"
    summary["development_eligible"] = eligible
    summary["recommend"] &= eligible
    if args.operation == "run":
        save(args.root/"confirmation.json", summary)
        with (args.root/"confirmation.csv").open("x") as f:
            f.write(csv)
    else:
        require(summary == read_json(args.root/"confirmation.json"), "Changed confirmation result")
        require(csv == (args.root/"confirmation.csv").read_text(), "Table mismatch")
    print(csv, "Recommend as default:", summary["recommend"])


if __name__ == "__main__":
    os.environ.setdefault("MUJOCO_GL", "egl")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation", choices=("preflight", "run", "audit", "replay"))
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--folder", type=Path, default=Path("runs/rsi-confirm"))
    p.add_argument("--model-python", type=Path, default=Path(".venv-rua/bin/python"))
    p.add_argument("--model", type=Path)
    p.add_argument("--workers", type=int, default=1)
    p.add_argument("--wording", action="store_true", help="Test the separately preregistered timing note")
    p.add_argument("--resume", action="store_true", help="Preserve a complete prefix after an interrupted run")
    args = p.parse_args()
    if args.resume and args.operation != "run":
        p.error("Use --resume only with run")
    if args.operation == "preflight":
        print(preflight())
    else:
        confirm(args)
