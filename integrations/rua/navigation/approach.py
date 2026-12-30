"""Verify the independently accepted arrival correction with fresh, live H1 programs."""

import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..contact.evidence import paired
from ..contact.inference import Inference
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import arrival, cue_study
from . import junction_study as study
from .route_study import collect, pack

ROBOT = "h1"
TEST = tuple(range(43008, 43040))
GUIDES = ("scoped", "tagged")
ARMS = ("heading", "arrival")


def settings(root):
    cal = read_json(root/"heading-calibration.json")["settings"]
    evidence = read_json(root/"arrival.json")
    require(evidence["heading"] == fingerprint(cal) and evidence["arms"] == arrival.ARMS
            and evidence["results"][ROBOT]["accept"], "Missing mechanical confirmation")
    base = cal[ROBOT]
    require(base["accept"] and base["controller"]["negative_x_gain"]
            and "arrival_m" not in base["controller"], "Expected unmodified heading profile")
    return dict(heading=base, arrival=dict(base, controller=dict(base["controller"],
                                                               arrival_m=arrival.ARMS["arrival"])))


def compare(rows, scores):
    groups = {k: [dict(seed=g[0]["seed"], outcome=dict(
        strict=all(r["score"]["strict"] for r in g),
        exit=all(r["score"]["exit"] for r in g))) for g in cue_study.triples(rows[k])] for k in ARMS}
    complete = paired(groups, *ARMS, lambda x: x["strict"])
    exits = paired(groups, *ARMS, lambda x: x["exit"])
    before, after = (rows[k] for k in ARMS)

    def added(key):
        return [[b["seed"], b["variant"]] for a, b in zip(before, after)
                if not a["outcome"][key] and b["outcome"][key]]

    first_drift = 0
    for a, b in zip(before, after):
        x, y = a["turns"][0], b["turns"][0]
        require(all(a[k] == b[k] for k in ("seed", "variant", "method", "instruction")) and
                all(x[k] == y[k] for k in ("user_sha256", "role_sha256", "rgb")) and
                x["tree"]["scene"] == y["tree"]["scene"], "Unpaired controller inputs")
        first_drift += x["generation"]["raw"] != y["generation"]["raw"]

    a, b = (scores[k] for k in ARMS)
    walls, falls = added("wall_ticks"), added("terminated")
    supported = (b["strict"] >= a["strict"]+10 and b["all_strict"] >= a["all_strict"]+4
                 and b["wall_episodes"] < a["wall_episodes"] and b["exit"] >= a["exit"]
                 and not (complete["lost"] or walls or falls or first_drift))
    return dict(complete=complete, exits=exits, new_walls=walls, new_falls=falls,
                different_first_replies=first_drift, supported=supported)


def report(data, params):
    require(list(data) == [ROBOT] and list(data[ROBOT]) == [f"{g}_{a}" for g in GUIDES for a in ARMS],
            "Unexpected approach comparison")
    sheet, decisions = [], {}
    for guide in GUIDES:
        rows, scores = {}, {}
        for arm in ARMS:
            rows[arm] = data[ROBOT][f"{guide}_{arm}"]
            group = {guide: rows[arm]}
            method = {guide: guide}
            if guide == "tagged":
                cue_study.examine(group, ROBOT, TEST, params[arm], method)
            else:
                study.examine(group, ROBOT, TEST, method, params[arm])
            scores[arm] = study.metrics(rows[arm])
            measured = {k: v for k, v in scores[arm].items() if k not in ("changed", "unchanged", "changed_exit")}
            sheet.append(dict(robot=ROBOT, method=f"{guide}_{arm}", **measured))
        decisions[guide] = compare(rows, scores)
    return table(sheet), dict(settings=params, test=list(TEST), records=fingerprint(data),
                              changes=decisions, accept=all(d["supported"] for d in decisions.values()))


def main():
    p = study.parser()
    p.description = __doc__
    p.set_defaults(folder=Path("runs/approach"))
    args = p.parse_args()
    if args.mode in ("fit", "seal"):
        p.error("Frozen mechanical comparison. Start with confirm.")
    root, folder = args.root, args.folder
    os.environ.setdefault("MUJOCO_GL", "egl")
    params = settings(root)
    arms = {f"{g}_{a}": (g, a) for g in GUIDES for a in ARMS}
    if args.mode == "confirm":
        folder.mkdir(parents=True, exist_ok=args.resume)
        with Inference(args.model) as agent:
            for name, (guide, arm) in arms.items():
                study.generate(agent, folder, ROBOT, name, guide, TEST, params[arm])
    archive, result, sheet = (root/f"approach.{ext}" for ext in ("jsonl.gz", "json", "csv"))
    if args.mode in ("confirm", "pack"):
        data = {ROBOT: study.load(folder, ROBOT, arms, TEST)}
        csv, summary = report(data, params)
        save_rows(archive, pack(data))
        save(result, summary)
        with sheet.open("x") as stream:
            stream.write(csv)
    data = collect(read(archive))
    csv, summary = report(data, params)
    require(summary == read_json(result) and csv == sheet.read_text(), "Changed approach results")
    print(csv)
    if args.mode == "replay":
        jobs = [(ROBOT, params[arms[name][1]], rows[i:i+12], args.pixels)
                for name, rows in data[ROBOT].items() for i in range(0, len(rows), 12)]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            print(sum(pool.map(study.replay, jobs)), "approach episodes replayed")


if __name__ == "__main__":
    main()
