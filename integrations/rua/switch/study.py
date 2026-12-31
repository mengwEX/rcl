"""Read two successive panels with the same pixels and instruction up to the change."""

import argparse
import gc
from contextlib import nullcontext
from itertools import product
from pathlib import Path

from ..contact.evidence import ROOT, paired, usage
from ..contact.fetch_improve import save_record
from ..contact.inference import Inference
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from ..sim_pool import physics_pool
from . import guides, paced, panel, trials
from .calibration import POSES

DEV_ROBOT = "h1hand"


def settings(root):
    servo = read_json(root/"servo.json")["settings"]
    active = {r: dict(pose=v["pose"], lead=v["lead"]) for r, v in servo.items()}
    active["h1"]["pose"] = read_json(root/"posture.json")["pose"]
    return active


def location(folder, robot, name, seed, branch):
    return folder/robot/name/f"{seed}-{branch}.json"


def runner(method):
    return paced if method in paced.METHODS else trials


def generate(args, robots, active, arms, seeds, choices=panel.CHOICES):
    from rcl.sim.backend import door_environment

    from .camera import camera
    images = args.folder/"images"
    images.mkdir(parents=True, exist_ok=args.resume)
    with Inference(args.model) as agent:
        for robot in robots:
            with door_environment(robot) as env, camera(env.unwrapped) as render:
                for name, (method, vision) in arms.items():
                    for seed, branch in product(seeds, choices):
                        file = location(args.folder, robot, name, seed, branch)
                        file.parent.mkdir(exist_ok=True, parents=True)
                        if not file.exists():
                            record = runner(method).episode(env, render, robot, active, agent,
                                                            method, vision, seed, branch, images)
                            save_record(file, record)
                        row = read_json(file)
                        runner(method).audit(row, robot, active, method, vision, seed, branch)
                        out = row["outcome"]
                        print(robot, name, seed, branch, len(row["turns"]), out["measured_ms"], int(out["strict"]),
                              flush=True)
            del env
            gc.collect()


def collect(folder, robots, arms, seeds, choices=panel.CHOICES):
    return [dict(robot=r, name=k, rows=[read_json(location(folder, r, k, s, i))
                 for s, i in product(seeds, choices)]) for r in robots for k in arms]


def group(rows):
    return [dict(seed=a["seed"], outcome=dict(both=a["outcome"]["strict"] and b["outcome"]["strict"],
                unstable=any(not r["outcome"]["stable"] for r in (a, b)),
                strict=sum(r["outcome"]["strict"] for r in (a, b))))
            for a, b in zip(rows[::2], rows[1::2])]


def first(t):
    return dict(t["tree"], snapshot=None), t["role"], t["user_sha256"], t["rgb"]


def examine(entries, robots, arms, seeds, active):
    require([(e["robot"], e["name"]) for e in entries] == list(product(robots, arms)), "Missing arm")
    reference = {}
    result = {}
    for e in entries:
        robot, name, rows = e["robot"], e["name"], e["rows"]
        method, vision = arms[name]
        require(len(rows) == len(seeds)*2, "Missing panel pair")
        for r, (s, i) in zip(rows, product(seeds, panel.CHOICES)):
            trials.audit(r, robot, active, method, vision, s, i)
            initial = first(r["turns"][0])
            original = reference.setdefault((robot, s), initial)
            require(initial[0] == original[0] and (initial[-1] == original[-1]) == (vision != "gray"),
                    "Starting state or camera drift")
        for a, b in zip(rows[::2], rows[1::2]):
            require(first(a["turns"][0]) == first(b["turns"][0]), "Second panel leaked into initial observation")
        episodes = [r["outcome"] for r in rows]
        stats = dict(n=len(rows), resets=len(seeds), both=sum(g["outcome"]["both"] for g in group(rows)),
                     unstable=sum(not o["stable"] for o in episodes),
                     **{key: sum(o[key] for o in episodes) for key in
                        ("strict", "first", "second", "in_window", "timing", "complete")}, **usage(rows))
        if method in guides.ALL:
            executed = [t for r in rows for t in r["turns"] if "receipt" in t]
            stats.update(one_line_pairs=sum(len(t["generation"]["raw"].strip().splitlines()) == 1
                         and len(t["receipt"]["reports"]) == 2 for t in executed),
                         press_batches=sum(bool(t["receipt"]["reports"]) for t in executed))
        if method in guides.CLOCKS:
            def prefix(r):
                return [(t["generation"]["raw"], t["rgb"], t["role"], t["user_sha256"])
                        for t in r["turns"] if t["tree"]["scene"]["tick"]*panel.TICK < panel.OFF]
            if vision == "live":
                for r in rows:
                    sequence = prefix(r)
                    ref = reference.setdefault(("press", robot, r["seed"], r["branch"]), sequence)
                    require(ref[0][1:] == sequence[0][1:], "Different first pressure input")
                stats["prefix_changes"] = sum(prefix(r) != reference["press", robot, r["seed"], r["branch"]]
                                              for r in rows)
            else:
                stats["prefix_changes"] = None
            stats["timer_rejections"] = sum("receipt" not in t for r in rows for t in r["turns"]
                                            if t["tree"]["scene"]["tick"]*panel.TICK >= panel.OFF)
        result.setdefault(robot, {})[name] = stats
    return result


def development(root, folder, stem, methods, dev, test):
    active = settings(root)
    robots = [DEV_ROBOT]
    arms = {k: [k, "live"] for k in methods}
    source, ledger = (root/f"{stem}-{ext}" for ext in ("development.jsonl.gz", "policy.json"))
    entries = list(read(source)) if folder is None else collect(folder, robots, arms, dev)
    scores = examine(entries, robots, arms, dev, active)[DEV_ROBOT]
    def rank(name):
        s = scores[name]
        return s["unstable"], -s["both"], -s["strict"], s["calls"], s["output_tokens"], name
    selected = min(scores, key=rank)
    policy = dict(active=active, records=fingerprint(entries), scores=scores, selected=selected, test=list(test),
                  arms=dict(arms, stale=[selected, "stale"], gray=[selected, "gray"]))
    if folder is not None:
        save_rows(source, entries)
        save(ledger, policy)
    require(policy == read_json(ledger), "Changed panel development record")
    print("Development", {k: (s["strict"], s["both"], s["calls"]) for k, s in scores.items()})
    return policy, entries


def report(entries, policy):
    scores = examine(entries, POSES, policy["arms"], policy["test"], policy["active"])
    summary = table([dict(robot=r, method=k, **s) for r, arms in scores.items() for k, s in arms.items()])
    changes = {}
    for robot in POSES:
        data = {e["name"]: group(e["rows"]) for e in entries if e["robot"] == robot}
        changes[robot] = []
        selected = policy["selected"]
        base = next(iter(data))
        pairs = [(base, k) for k in policy["scores"] if k != base]+[(k, selected) for k in ("gray", "stale")]
        if set(policy["scores"]) == set(guides.METHODS):
            pairs.extend([("series", "sensed_series"), ("sensed", "sensed_series")])
        if set(policy["scores"]) == set(guides.CLOCKS):
            pairs.append(("literal", "remaining"))
        for a, b in pairs:
            effect = paired(data, a, b, lambda o: o["both"])
            hazard = paired(data, a, b, lambda o: o["unstable"])
            effect.update(new_unstable=hazard["gained"],
                          supported=(len(effect["gained"]) >= len(effect["lost"])+6 and
                                     not hazard["gained"] and scores[robot][b]["strict"] >= scores[robot][a]["strict"]))
            changes[robot].append(effect)
    return summary, dict(policy=fingerprint(policy), records=fingerprint(entries), changes=changes)


def replay(job):
    from rcl.sim.backend import door_environment

    from .camera import camera
    robot, active, rows, pixels = job
    with door_environment(robot) as env, (camera(env.unwrapped) if pixels else nullcontext()) as render:
        for r in rows:
            runner(r["method"]).audit(r, robot, active, r["method"], r["vision"], r["seed"], r["branch"],
                                      env=env, render=render)
    del env
    gc.collect()
    print(robot, len(rows), flush=True)
    return len(rows)


def run(stem="pressure", methods=trials.METHODS, dev=panel.DEV, test=panel.TEST, *,
        choices=panel.CHOICES, prepare=development, evaluate=report):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("fit", "seal", "confirm", "pack", "audit", "replay"))
    p.add_argument("--folder", type=Path, default=Path("runs")/stem)
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--model", type=Path)
    p.add_argument("--workers", type=int, default=2)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--pixels", action="store_true")
    args = p.parse_args()
    if args.mode == "fit":
        generate(args, [DEV_ROBOT], settings(args.root), {m: [m, "live"] for m in methods}, dev, choices)
        return
    policy, previous = prepare(args.root, args.folder if args.mode == "seal" else None, stem, methods, dev, test)
    if args.mode == "seal":
        return
    archive, ledger, sheet = (args.root/f"{stem}.{ext}" for ext in ("jsonl.gz", "json", "csv"))
    if args.mode == "confirm":
        generate(args, POSES, policy["active"], policy["arms"], test, choices)
    if args.mode in ("confirm", "pack"):
        entries = collect(args.folder, POSES, policy["arms"], test, choices)
        csv, data = evaluate(entries, policy)
        save_rows(archive, entries)
        save(ledger, data)
        with sheet.open("x") as stream:
            stream.write(csv)
    else:
        entries = list(read(archive))
        csv, data = evaluate(entries, policy)
    require(read_json(ledger) == data and sheet.read_text() == csv, "Panel evidence drift")
    print(csv)
    if args.mode == "replay":
        jobs = [(e["robot"], policy["active"], e["rows"][i:i+8], args.pixels)
                for e in previous+entries for i in range(0, len(e["rows"]), 8)]
        with physics_pool(args.workers) as pool:
            print(sum(pool.imap(replay, jobs)), "operator trials replayed")


if __name__ == "__main__":
    run()
