"""At a three-way junction only an earlier lamp measurement disambiguates the correct branch."""

import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..contact.evidence import paired
from ..contact.inference import Inference
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import cue, junction
from . import junction_study as study
from . import junction_trials as live
from .calibration import ROBOTS
from .route_study import collect, pack

DEV = tuple(range(35400, 35406))
TEST = tuple(range(36000, 36024))
METHODS = {k: k for k in cue.HISTORY}
PAIRS = (("current", "recent"), ("recent", "journal"), ("current", "journal"), ("current", "remember"),
         ("journal", "remember"), ("masked", "journal"))
LATE = {k: k for k in ("journal", *cue.DELAYED)}
FRESH = tuple(range(38400, 38424))
CONTRASTS = (("journal", "attend"), ("journal", "lit"), ("journal", "tagged"),
             ("attend", "lit"), ("lit", "tagged"), ("blind_id", "lit"), ("blind_tag", "tagged"))


def exposure(row, turn):
    """Check only recorded sensor values. The fixture is not part of the operator prompt."""
    tick = turn["tree"]["scene"]["tick"]
    expected = cue.lights(row["seed"], row["variant"], tick, hidden=row["method"] in cue.HIDDEN)
    tags = {k: [c] for k, c in expected.items() if c != "off"}
    actual = {k: v["tags"] for k, v in turn["tree"]["scene"]["objects"].items() if v.get("tags")}
    require(actual == tags, "Incorrect or leaked cue tags")


def triples(rows):
    return [rows[i:i+3] for i in range(0, len(rows), 3)]


def end_inputs(group):
    """Only compare decisions with identical successful motion prefixes and no failed attempts."""
    turns = []
    for r in group:
        motion = []
        turn = None
        for t in r["turns"]:
            if t["tree"]["scene"]["tick"] == junction.CHANGE:
                turn = t
                break
            status = t["result"]["status"]
            if status == "succeeded":
                motion.append(t["generation"]["raw"].strip())
            elif status != "remembered":
                return None
        route = [f"body.go({k})" for k in junction.signs(r["seed"])[0][:2]]
        if turn is None or motion != route:
            return None
        turns.append(turn)
    return turns


def examine(data, robot, seeds, params, methods=METHODS):
    require(list(data) == list(methods), "Incomplete cue comparisons")
    summary = {}
    for method, rows in data.items():
        require([(r["seed"], r["variant"]) for r in rows] == study.cases(seeds), "Wrong cue split")
        for row, initial in zip(rows, data[next(iter(methods))]):
            require("advice" not in row, "Unexpected guide edit")
            live.audit(row, robot, row["seed"], row["variant"], params, method, True)
            for turn in row["turns"]:
                exposure(row, turn)
            first, other = row["turns"][0], initial["turns"][0]
            same = method not in cue.HIDDEN
            require((first["rgb"] == other["rgb"]) == same and
                    (first["user_sha256"] == other["user_sha256"]) == same and
                    (first["role_sha256"] == other["role_sha256"]) == (method != "remember"),
                    "Different initial sensor or instruction")
        eligible = distinct = same_inputs = 0
        for group in triples(rows):
            n = 1 if method in cue.HIDDEN else 3
            require(len({r["instruction"] for r in group}) == 1 and
                    all(len({r["turns"][0][key] for r in group}) == n for key in ("rgb", "user_sha256")),
                    "Different request, missing cue or leaked initial state")
            turns = end_inputs(group)
            if turns is not None:
                eligible += 1
                require(len({t["rgb"] for t in turns}) == 1, "Changed current frame after identical prefix")
                variants = len({t["user_sha256"] for t in turns})
                same_inputs += variants == 1
                distinct += len({t["generation"]["raw"] for t in turns}) == 3
                if method != "remember":
                    visible = method in ("journal", "attend", "lit", "tagged")
                    require(variants == (3 if visible else 1), "Historical measurement leakage")
                if method in cue.DELAYED:
                    menus = [cue.options(method, t["tree"], 4) for t in turns]
                    require(menus[0] == menus[1] == menus[2] and len(menus[0]) == (0 if method == "attend" else 3),
                            "Current choices depend on prior observations")
        turns = [t for r in rows for t in r["turns"]]
        base = study.metrics(rows)
        for k in ("changed", "unchanged", "changed_exit", "stale"):
            del base[k]
        summary[method] = dict(**base, clean_prefix_sets=eligible, same_fork_prompt=same_inputs,
                               different_fork_answers=distinct,
                               notes=sum(t["result"]["status"] == "remembered" for t in turns))
    return summary


def compare(data, results, old, new):
    groups = {k: [dict(seed=g[0]["seed"], outcome=dict(
        exits=all(r["score"]["exit"] for r in g), strict=all(r["score"]["strict"] for r in g)))
                  for g in triples(data[k])] for k in (old, new)}
    paired_exits = paired(groups, old, new, lambda x: x["exits"])
    paired_strict = paired(groups, old, new, lambda x: x["strict"])
    a, b = results[old], results[new]
    return dict(before=old, after=new, all_exits=paired_exits, all_strict=paired_strict,
                strict_change=b["strict"]-a["strict"],
                supported=(b["strict"] >= a["strict"]+12 and b["all_exits"] >= a["all_exits"]+4
                           and not paired_strict["lost"] and b["wall_episodes"] <= a["wall_episodes"]
                           and b["falls"] <= a["falls"]))


def development(root, folder=None, *, stem="cue", methods=METHODS, test=TEST):
    path = root/f"{stem}-development.jsonl.gz"
    params = read_json(root/"heading-calibration.json")["settings"]
    require(all(params[r]["accept"] for r in ROBOTS), "Unselected heading controller")
    robot = study.ROBOT
    block = {robot: study.load(folder, robot, methods, DEV)} if folder else collect(read(path))
    require(list(block) == [robot], "Wrong development device")
    scores = examine(block[robot], robot, DEV, params[robot], methods)
    policy = dict(settings=params, dev=fingerprint(block), test=list(test), scores=scores, methods=methods)
    if folder:
        save_rows(path, pack(block))
        save(root/f"{stem}-policy.json", policy)
    require(policy == read_json(root/f"{stem}-policy.json"), "Changed cue development records")
    print("Development", {k: (v["strict"], v["all_exits"], v["notes"]) for k, v in scores.items()})
    return policy, block


def report(data, policy, pairs=PAIRS):
    require(list(data) == list(ROBOTS), "Incomplete cue devices")
    summary, comparisons = [], {}
    for robot, rows in data.items():
        scores = examine(rows, robot, policy["test"], policy["settings"][robot], policy["methods"])
        summary.extend(dict(robot=robot, method=k, **v) for k, v in scores.items())
        comparisons[robot] = [compare(rows, scores, a, b) for a, b in pairs]
    return table(summary), dict(records=fingerprint(data), policy=fingerprint(policy), changes=comparisons)


def main():
    p = study.parser()
    p.description = __doc__
    p.set_defaults(folder=Path("runs/cue"))
    p.add_argument("--delayed", action="store_true", help="Offer currently lit IDs or tag calls after travel")
    args = p.parse_args()
    root, folder = args.root, args.folder
    stem, methods, test, pairs = ("cue", METHODS, TEST, PAIRS)
    if args.delayed:
        stem, methods, test, pairs = ("delayed", LATE, FRESH, CONTRASTS)
        if folder == Path("runs/cue"):
            folder = Path("runs/delayed")
    os.environ.setdefault("MUJOCO_GL", "egl")
    if args.mode == "fit":
        folder.mkdir(parents=True, exist_ok=args.resume)
        params = read_json(root/"heading-calibration.json")["settings"]
        with Inference(args.model) as agent:
            for k in methods:
                study.generate(agent, folder, study.ROBOT, k, k, DEV, params[study.ROBOT])
        return
    policy, dev = development(root, folder if args.mode == "seal" else None, stem=stem, methods=methods, test=test)
    if args.mode == "seal":
        return
    if args.mode == "confirm":
        folder.mkdir(parents=True, exist_ok=args.resume)
        with Inference(args.model) as agent:
            for robot in ROBOTS:
                for k in methods:
                    study.generate(agent, folder, robot, k, k, test, policy["settings"][robot])
    path = root/f"{stem}.jsonl.gz"
    if args.mode in ("confirm", "pack"):
        data = {r: study.load(folder, r, methods, test) for r in ROBOTS}
        csv, result = report(data, policy, pairs)
        save_rows(path, pack(data))
        save(root/f"{stem}.json", result)
        with (root/f"{stem}.csv").open("x") as dest:
            dest.write(csv)
    records = collect(read(path))
    csv, result = report(records, policy, pairs)
    require(csv == (root/f"{stem}.csv").read_text() and result == read_json(root/f"{stem}.json"), "Cue report drift")
    print(csv)
    if args.mode == "replay":
        jobs = [(robot, policy["settings"][robot], rows[i:i+12], args.pixels)
                for block in (dev, records) for robot, group in block.items() for rows in group.values()
                for i in range(0, len(rows), 12)]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            print(sum(pool.map(study.replay, jobs)), "cue episodes replayed")


if __name__ == "__main__":
    main()
