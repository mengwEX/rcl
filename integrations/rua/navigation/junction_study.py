"""Paired continuations of the same physical reset with changing direction signs."""

import argparse
import gc
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..contact.evidence import ROOT
from ..contact.fetch_improve import save_record
from ..contact.inference import Inference
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import junction_trials as live
from .calibration import ROBOTS
from .route_study import collect, pack

DEV = tuple(range(30240, 30246))
TEST = tuple(range(30480, 30504))
ROBOT = "h1hand"


def cases(seeds):
    return [(seed, v) for seed in seeds for v in range(3)]


def generate(agent, folder, robot, name, method, seeds, params, *, advice=""):
    from rcl.sim.backend import maze_environment
    out, images = folder/robot/name, folder/"images"
    out.mkdir(parents=True, exist_ok=True)
    images.mkdir(exist_ok=True)
    with maze_environment(robot) as env:
        for seed, v in cases(seeds):
            file = out/f"{seed}-{v}.json"
            if not file.exists():
                record = live.episode(env, agent, robot, seed, v, params, method, name != "gray", images,
                                      advice=advice)
                save_record(file, record)
            r = read_json(file)
            require(r.get("advice", "") == advice, "Wrong interface note")
            live.audit(r, robot, seed, v, params, method, name != "gray")
            print(robot, name, seed, v, len(r["turns"]), r["outcome"]["ticks"],
                  r["score"]["stations"], r["outcome"]["wall_ticks"], int(r["score"]["strict"]), flush=True)
    del env
    gc.collect()


def load(folder, robot, methods, seeds):
    return {name: [read_json(folder/robot/name/f"{s}-{v}.json") for s, v in cases(seeds)] for name in methods}


def metrics(rows):
    triples = [rows[i:i+3] for i in range(0, len(rows), 3)]
    turns = [t for row in rows for t in row["turns"]]
    return dict(episodes=len(rows), resets=len(triples), strict=sum(r["score"]["strict"] for r in rows),
                prefix=sum(r["score"]["prefix"] for r in rows), exit=sum(r["score"]["exit"] for r in rows),
                unchanged=sum(r["score"]["strict"] for r in rows if r["variant"] == 0),
                changed=sum(r["score"]["strict"] for r in rows if r["variant"]),
                changed_exit=sum(r["score"]["exit"] for r in rows if r["variant"]),
                all_exits=sum(all(r["score"]["exit"] for r in group) for group in triples),
                all_strict=sum(all(r["score"]["strict"] for r in group) for group in triples),
                same_first=sum(len({r["turns"][0]["generation"]["raw"] for r in group}) == 1 for group in triples),
                wall_episodes=sum(r["outcome"]["wall_ticks"] > 0 for r in rows),
                falls=sum(r["outcome"]["terminated"] for r in rows), calls=len(turns),
                stale=sum((t["result"].get("error") or {}).get("code") == "STALE" for t in turns),
                rejected=sum(t["result"]["status"] == "rejected" for t in turns),
                **{k: sum(t["generation"][k] for t in turns) for k in ("input_tokens", "output_tokens")})


def examine(rows, robot, seeds, methods, params, steering=None, *, advice=""):
    require(list(rows) == list(methods), "Missing or extra guide")
    for name, method in methods.items():
        group = rows[name]
        require([(r["seed"], r["variant"]) for r in group] == cases(seeds), "Incomplete triples")
        for i, r in enumerate(group):
            require(r.get("advice") == (advice if method in live.ADVISED else None), "Changed interface note")
            live.audit(r, robot, r["seed"], r["variant"], steering if name == "steer" else params,
                       method, name != "gray")
            first = r["turns"][0]
            initial = group[3*(i//3)]["turns"][0]
            base = rows[next(iter(rows))][i]["turns"][0]
            require(first["tree"]["scene"] == initial["tree"]["scene"] and
                    all(first[k] == initial[k] for k in ("user_sha256", "role_sha256", "rgb")) and
                    (first["rgb"] == base["rgb"]) == (name != "gray"), "Changed starting observation")
            if name == "guard":
                require(all(first[k] == base[k] for k in ("user_sha256", "role_sha256")), "Different guard input")
            if name == "steer":
                control = rows[method][i]["turns"][0]
                require(all(first[k] == control[k] for k in ("user_sha256", "role_sha256", "rgb")) and
                        first["tree"]["scene"] == control["tree"]["scene"], "Different controller input")
    return {k: metrics(v) for k, v in rows.items()}


def delta(rows, before, after, scores, *, dev):
    a, b = scores[before], scores[after]
    def changes(win):
        return [[y["seed"], y["variant"]] for x, y in zip(rows[before], rows[after])
                if y["score"]["strict"] == win and x["score"]["strict"] != win]
    gained, lost = changes(True), changes(False)
    minimum = 3 if dev else 12
    ok = (len(gained)-len(lost) >= minimum and b["changed_exit"]-a["changed_exit"] >= minimum and
          b["wall_episodes"] <= a["wall_episodes"] and b["falls"] <= a["falls"])
    if after == "steer":
        ok = (len(gained)-len(lost) >= 8 and len(lost) <= 2 and b["wall_episodes"] < a["wall_episodes"] and
              b["falls"] <= a["falls"] and b["exit"] >= a["exit"])
    elif dev:
        ok = ok and not lost
    else:
        ok = ok and b["all_exits"] >= a["all_exits"]+4 and b["unchanged"] >= a["unchanged"]
    return dict(before=before, after=after, gained=gained, lost=lost, supported=ok)


def comparisons(rows, scores, control=None):
    candidates = [("raw", k) for k in live.METHODS[1:]]+[("guard", "index"), ("index", "visit")]
    if control:
        candidates.append(("gray", control))
    if "steer" in rows:
        candidates.append(("visit", "steer"))
    return [delta(rows, a, b, scores, dev=not control) for a, b in candidates]


def development(root, settings, folder=None):
    archive = root/"junction-development.jsonl.gz"
    methods = {name: name for name in live.METHODS}
    if folder is not None:
        data = {ROBOT: load(folder, ROBOT, methods, DEV)}
    else:
        data = collect(read(archive))
    require(list(data) == [ROBOT], "Incorrect development device")
    rows = data[ROBOT]
    scores = examine(rows, ROBOT, DEV, methods, settings[ROBOT])
    changes = comparisons(rows, scores)
    eligible = [d["after"] for d in changes if d["before"] == "raw" and d["supported"]]
    def rank(key):
        r = scores[key]
        return -r["strict"], -r["all_exits"], r["output_tokens"], r["calls"], key
    selected = min(eligible, key=rank, default=None)
    steering = read_json(root/"heading-calibration.json")["settings"]
    policy = dict(settings=settings, steering=steering, scores=scores, changes=changes,
                  selected=selected, dev=fingerprint(data),
                  methods=dict(methods, gray=selected or "visit"), test=list(TEST))
    file = root/"junction-policy.json"
    if folder is not None:
        save_rows(archive, pack(data))
        save(file, policy)
    require(policy == read_json(file), "Changed development observations, selection or settings")
    print("Development", {k: (v["strict"], v["changed_exit"], v["all_exits"]) for k, v in scores.items()},
          "selected", selected)
    return policy, data


def arms(policy, robot):
    methods = dict(policy["methods"])
    if policy["steering"][robot]["accept"]:
        methods["steer"] = "visit"
    return methods


def profile(policy, robot, name):
    return policy["steering" if name == "steer" else "settings"][robot]


def report(data, policy):
    require(list(data) == list(ROBOTS), "Incomplete device comparison")
    table_rows, changes = [], {}
    for robot, rows in data.items():
        scores = examine(rows, robot, TEST, arms(policy, robot), policy["settings"][robot],
                         policy["steering"][robot])
        changes[robot] = comparisons(rows, scores, policy["methods"]["gray"])
        table_rows.extend(dict(robot=robot, method=name, **s) for name, s in scores.items())
    return table(table_rows), dict(changes=changes, records=fingerprint(data), policy=fingerprint(policy))


def replay(job):
    from rcl.sim.backend import maze_environment
    robot, params, rows, pixels = job
    with maze_environment(robot) as env:
        for r in rows:
            live.replay(env, r, params, pixels)
    del env
    gc.collect()
    print(robot, len(rows), "checked", flush=True)
    return len(rows)


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("fit", "seal", "confirm", "pack", "audit", "replay"))
    p.add_argument("--model", type=Path)
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--folder", type=Path, default=Path("runs/junction"))
    p.add_argument("--resume", action="store_true")
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--pixels", action="store_true")
    return p


def main():
    args = parser().parse_args()
    root, folder = args.root, args.folder
    os.environ.setdefault("MUJOCO_GL", "egl")
    settings = read_json(root/"junction-calibration.json")["settings"]
    if args.mode == "fit":
        folder.mkdir(parents=True, exist_ok=args.resume)
        with Inference(args.model) as agent:
            for name in live.METHODS:
                generate(agent, folder, ROBOT, name, name, DEV, settings[ROBOT])
        return
    policy, dev = development(root, settings, folder if args.mode == "seal" else None)
    if args.mode == "seal":
        return
    if args.mode == "confirm":
        folder.mkdir(parents=True, exist_ok=args.resume)
        with Inference(args.model) as agent:
            for robot in ROBOTS:
                for name, method in arms(policy, robot).items():
                    generate(agent, folder, robot, name, method, TEST, profile(policy, robot, name))
    archive = root/"junction.jsonl.gz"
    if args.mode in ("confirm", "pack"):
        data = {r: load(folder, r, arms(policy, r), TEST) for r in ROBOTS}
        csv, results = report(data, policy)
        save_rows(archive, pack(data))
        save(root/"junction.json", results)
        with (root/"junction.csv").open("x") as f:
            f.write(csv)
    data = collect(read(archive))
    csv, results = report(data, policy)
    require(results == read_json(root/"junction.json") and csv == (root/"junction.csv").read_text(), "Report drift")
    print(csv)
    if args.mode == "replay":
        jobs = [(robot, profile(policy, robot, name), records[i:i+12], args.pixels)
                for block in (dev, data) for robot, group in block.items() for name, records in group.items()
                for i in range(0, len(records), 12)]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            print(sum(pool.map(replay, jobs)), "junction episodes replayed")


if __name__ == "__main__":
    main()
