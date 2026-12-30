"""Freeze, run or reproduce the paired closed-loop humanoid study."""

import argparse
import gc
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from rcl.compact import catalog

from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import calibration, improve, push
from .calibration import ROBOTS, strict
from .evidence import ROOT, audit_turns, paired, usage
from .inference import Inference

TEST = tuple(range(9200, 9264))
DEV = improve.DISCOVERY
METHODS = ("plain", "typed", "nominal", "learned", "calibrated")
FOLDERS = {"plain": "baseline", "typed": "typed", "nominal": "stroke"}


def seal(source, root):
    root.mkdir(exist_ok=True, parents=True)
    profiles = {}
    for robot in ROBOTS:
        ledger = read_json(source/"learn"/(robot+".json"))
        profiles[robot] = ledger["spec"]
        save_rows(root/(robot+"-calibration.jsonl.gz"), [ledger])
    data = {m: [read_json(source/folder/f"{s}.json") for s in DEV] for m, folder in FOLDERS.items()}
    rules = read_json(source/"guides/learned.json")
    for i in range(1, len(rules["rounds"])+1):
        data[f"trial{i}"] = [read_json(source/f"guides/{i}/{s}.json") for s in DEV]
    save_rows(root/"push-development.jsonl.gz",
              [dict(method=name, record=r) for name, rows in data.items() for r in rows])
    frozen = dict(profiles=profiles, rules=rules, guides=push.GUIDES, dev=fingerprint(data),
                  calibration={r: fingerprint(read_json(source/"learn"/(r+".json"))) for r in ROBOTS})
    save(root/"push-policy.json", frozen)


def setup(method, robot, frozen):
    if method in ("plain", "typed"):
        return method, None, []
    spec = frozen["profiles"][robot] if method == "calibrated" else push.NOMINAL
    if method.startswith("trial"):
        edits = frozen["rules"]["rounds"][int(method[5:])-1]["edits"]
    else:
        edits = [] if method == "nominal" else frozen["rules"]["selected"]
    return "stroke", spec, edits


def runs(folder, robot, method):
    return [read_json(folder/robot/method/f"{s}.json") for s in TEST]


def audit_row(r, robot, method, frozen, sim=None, pixels=False):
    from .push import GUIDES, LIMIT, feedback, instruction, repeated, view

    guide, spec, edits = setup(method, robot, frozen)
    seed = r["seed"]
    require(robot == r["robot"] and instruction(seed) == r["instruction"], "Wrong robot or task")
    first = r["turns"][0]["tree"]
    require(first["robot"] == robot+"-push-v0" and first["scene"]["remaining_ms"] == 10000,
            "Unexpected initial state")
    for tree in [t["tree"] for t in r["turns"]]+[r["end"]]:
        cap = next(n for n in tree["nodes"] if n["path"] == "left.hand")["actions"]["path"]
        require(cap.get("sweep") == spec, "Changed calibration")
    camera = None
    if sim:
        sim.reset(seed)
        if pixels:
            from rcl.sim.camera import capture

            def camera():
                return capture(sim)

    def build(tree, history):
        return view(tree, catalog(tree), r["instruction"], history, edits)
    audit_turns(r, GUIDES[guide], LIMIT, build, feedback,
                lambda h: "repeat" in edits and repeated(h), sim, camera)
    o = r["outcome"]
    require(o["seed"] == seed and o["task"] == "push" and o["ticks"] == r["end"]["scene"]["tick"] and
            o["initial_box_m"] == first["scene"]["objects"]["box"]["position_m"] and
            o["final_box_m"] == r["end"]["scene"]["objects"]["box"]["position_m"] and
            o["started_in_goal"] == (o["initial_m"] < .05) and o["success_bar"] == 700 and
            o["passed"] == ((o["episode_return"] >= 700) if (o["truncated"] or o["terminated"]) else None),
            "Episode result drift")
    dispatched = [t["receipt"] for t in r["turns"] if "receipt" in t]
    if dispatched:
        require(dispatched[-1]["episode"] == o, "Wrong final receipt")
    else:
        require(o["ticks"] == o["hand_contact_ticks"] == 0, "Motion without a request")
    if sim:
        require(o == sim.episode.summary(), "Physics outcome changed")


def development(root):
    frozen = read_json(root/"push-policy.json")
    require(frozen["guides"] == push.GUIDES, "Unexpected role edits")
    for robot in ROBOTS:
        (ledger,) = read(root/(robot+"-calibration.jsonl.gz"))
        require(frozen["calibration"][robot] == fingerprint(ledger), "Calibration history drift")

        def fetch(name, spec):
            require(name == robot, "Wrong calibration robot")
            return ledger["trials"][fingerprint(spec)]
        require(calibration.search(robot, fetch) == ledger and frozen["profiles"][robot] == ledger["spec"],
                "Wrong calibration selection")
    data = {}
    for row in read(root/"push-development.jsonl.gz"):
        data.setdefault(row["method"], []).append(row["record"])
    require(frozen["dev"] == fingerprint(data), "Development archive changed")
    for method, rows in data.items():
        require([r["seed"] for r in rows] == list(DEV), "Incomplete development")
        for row in rows:
            audit_row(row, "h1hand", method, frozen)
    require(improve.search(data["nominal"], lambda i, edits: data[f"trial{i}"]) == frozen["rules"],
            "Wrong interface selection")
    return frozen, data


def confirm(args, frozen):
    from rcl.sim import Humanoid

    args.folder.mkdir(exist_ok=args.resume, parents=True)
    images = args.folder/"images"
    images.mkdir(exist_ok=args.resume)
    # One model instance. Each method has a new session and fresh, unshared history.
    with Inference(args.model) as agent:
        for robot in ROBOTS:
            for method in METHODS:
                directory = args.folder/robot/method
                directory.mkdir(parents=True, exist_ok=args.resume)
                guide, spec, edits = setup(method, robot, frozen)
                with Humanoid("push", robot, TEST[0], sweep=spec) as sim:
                    for seed in TEST:
                        path = directory/f"{seed}.json"
                        if not path.exists():
                            row = push.episode(sim, agent, seed, images, guide, edits)
                            tmp = path.with_suffix(".writing")
                            save(tmp, row)
                            tmp.rename(path)
                        row = read_json(path)
                        require(row["seed"] == seed, "Wrong seed")
                        audit_row(row, robot, method, frozen)
                        print(robot, method, seed, len(row["turns"]), row["outcome"]["ticks"],
                              int(strict(row["outcome"])), flush=True)
                del sim
                gc.collect()


def metrics(rows):
    items = [r for r in rows if not r["outcome"]["started_in_goal"]]
    wins = [r for r in items if strict(r["outcome"])]
    costs = usage(rows)
    costs.pop("errors")
    return dict(episodes=len(rows), env_pass=sum(r["outcome"]["passed"] is True for r in rows),
                eligible=len(items), strict=len(wins), contacts=sum(r["outcome"]["hand_contact_ticks"] > 0 for r in items),
                drops=sum(r["outcome"]["dropped"] for r in items),
                later_wins=sum(sum("receipt" in t for t in r["turns"]) > 1 for r in wins),
                ticks=sum(r["outcome"]["ticks"] for r in rows), **costs)


def results(records, frozen):
    rows, ledger = [], {}
    for robot in ROBOTS:
        group = records[robot]
        scores = {}
        for method in METHODS:
            data = group[method]
            require([r["seed"] for r in data] == list(TEST), "Incomplete confirmation")
            for r, original in zip(data, group["plain"]):
                audit_row(r, robot, method, frozen)
                require(original["turns"][0]["rgb"] == r["turns"][0]["rgb"]
                        and original["turns"][0]["tree"]["scene"] == r["turns"][0]["tree"]["scene"],
                        "Different reset observation")
            scores[method] = metrics(data)
            rows.append(dict(robot=robot, method=method, **scores[method]))
        options = {}
        for lhs, rhs in (("typed", "nominal"), ("nominal", "learned"),
                         ("learned", "calibrated"), ("typed", "calibrated")):
            changes = paired(group, lhs, rhs, strict)
            a, b = scores[lhs], scores[rhs]
            delta = b["strict"]-a["strict"]
            if rhs == "learned":
                ok = (not changes["lost"] and b["drops"] <= a["drops"] and
                      100*b["output_tokens"] <= 95*a["output_tokens"] and b["input_tokens"] <= a["input_tokens"])
            elif lhs == "learned":
                ok = delta >= 3 and b["drops"] <= a["drops"] and len(changes["lost"]) <= a["strict"]//5
            else:
                ok = delta >= 10 and b["drops"] < a["drops"] and b["output_tokens"] <= a["output_tokens"]
            options[lhs+"-"+rhs] = dict(**changes, eligible=ok)
        ledger[robot] = options
    checks = {name: all(ledger[r][name]["eligible"] for r in ROBOTS) for name in ledger[ROBOTS[0]]}
    return table(rows), dict(changes=ledger, supported=checks)


def replay(chunk):
    from rcl.sim import Humanoid
    robot, method, frozen, rows, pixels = chunk
    with Humanoid("push", robot, rows[0]["seed"], sweep=setup(method, robot, frozen)[1]) as sim:
        for row in rows:
            audit_row(row, robot, method, frozen, sim, pixels)
    del sim
    gc.collect()
    return len(rows)


def main(args):
    root = args.root
    if args.mode == "seal":
        seal(args.folder, root)
    frozen, dev = development(root)
    print("Verified development trials and selections")
    if args.mode == "seal":
        return
    if args.mode == "confirm":
        confirm(args, frozen)
    if args.mode in ("pack", "confirm"):
        data = {r: {m: runs(args.folder, r, m) for m in METHODS} for r in ROBOTS}
        csv, ledger = results(data, frozen)
        save_rows(root/"push.jsonl.gz", [dict(method=m, record=row) for r in ROBOTS for m in METHODS
                                        for row in data[r][m]])
        save(root/"push.json", ledger)
        with (root/"push.csv").open("x") as f:
            f.write(csv)
        print(csv)
        return
    data = {r: {m: [] for m in METHODS} for r in ROBOTS}
    for entry in read(root/"push.jsonl.gz"):
        row = entry["record"]
        data[row["robot"]][entry["method"]].append(row)
    csv, ledger = results(data, frozen)
    require(csv == (root/"push.csv").read_text() and ledger == read_json(root/"push.json"), "Report differs")
    print(csv, ledger["supported"])
    if args.mode == "replay":
        chunks = [("h1hand", m, frozen, rows, args.pixels) for m, rows in dev.items()]
        chunks.extend((r, m, frozen, data[r][m][i:i+8], args.pixels)
                      for r in ROBOTS for m in METHODS for i in range(0, len(TEST), 8))
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            print(sum(pool.map(replay, chunks)), "closed-loop episodes replayed")
            if args.calibration:
                for r in ROBOTS:
                    (ledger,) = read(root/(r+"-calibration.jsonl.gz"))
                    for record in ledger["trials"].values():
                        require(calibration.trial(pool, r, record["calibration"]) == record, "Calibration drift")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("seal", "confirm", "pack", "audit", "replay"))
    p.add_argument("--folder", type=Path, default=Path("runs/contact-push"))
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--model", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--calibration", action="store_true")
    p.add_argument("--pixels", action="store_true")
    os.environ.setdefault("MUJOCO_GL", "egl")
    main(p.parse_args())
