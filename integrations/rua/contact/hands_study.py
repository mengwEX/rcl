"""Hand selection and idle-hand geometry on independent paired Push resets."""

import argparse
import gc
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import hands, hands_calibration, parking, push, review
from .calibration import ROBOTS, strict
from .evidence import ROOT, paired
from .fetch_improve import save_record
from .inference import Inference

DEVELOP = tuple(range(15000, 15016))
TEST = tuple(range(15100, 15148))
DEV_ROBOT = "h1hand"
METHODS = ("single", "follow", "parked", "reverse", "axis")
PRESENTATIONS = ("parked", "reverse", "lines", "lines_reverse", "paths", "paths_reverse")
ORDER_TEST = tuple(range(22000, 22032))


def settings(root):
    profiles = hands_calibration.verify(list(read(root/"hands-calibration.jsonl.gz")))
    fixed = parking.select(list(read(root/"parking.jsonl.gz")), profiles["profiles"])
    left = read_json(root/"push-policy.json")["profiles"]
    return {robot: dict(single=left[robot], both=fixed["profiles"][robot]) for robot in ROBOTS}


def options(cal, method):
    if method == "single":
        return dict(sweep=cal["single"])
    return dict(sweep=cal["both"]["sweep"], two_hands=True,
                park_m=None if method == "follow" else cal["both"]["park_m"])


def generate(agent, folder, robot, method, seeds, cal):
    from rcl.sim import Humanoid
    target, images = folder/robot/method, folder/"images"
    target.mkdir(exist_ok=True, parents=True)
    images.mkdir(exist_ok=True)
    conf = options(cal, method)
    with Humanoid("push", robot, seeds[0], **conf) as sim:
        for seed in seeds:
            path = target/f"{seed}.json"
            if not path.exists():
                row = push.episode(sim, agent, seed, images, interface=hands.interface(seed, method))
                save_record(path, row)
            row = read_json(path)
            hands.audit(row, robot, seed, method, conf)
            o, sel = row["outcome"], hands.selection(row)
            print(robot, method, seed, sel["sides"], o["ticks"], int(o["dropped"]),
                  int(strict(o)), int(sel["matched_win"]), flush=True)
    del sim
    gc.collect()


def load(folder, robot, seeds, methods=METHODS):
    return {name: [read_json(folder/robot/name/f"{s}.json") for s in seeds] for name in methods}


def same_input(group):
    for follow, parked in zip(group["follow"], group["parked"]):
        require(follow["system"] == parked["system"] and
                follow["turns"][0]["user_sha256"] == parked["turns"][0]["user_sha256"],
                "Initial two-hand text differs")


def check(group, robot, seeds, cal, methods=METHODS):
    require(list(group) == list(methods), "Unexpected hand selection arms")
    for name, rows in group.items():
        require([r["seed"] for r in rows] == list(seeds), "Incomplete hand selection block")
        for r in rows:
            hands.audit(r, robot, r["seed"], name, options(cal, name))
    review.verify_views(group)
    if "follow" in group:
        same_input(group)
    return {k: hands.metrics(v) for k, v in group.items()}


def comparison(group, old, new):
    def adapt(method):
        return [dict(seed=r["seed"], outcome=hands.selection(r)) for r in group[method]]
    starts = {}
    for name in (old, new):
        starts[name] = [r["outcome"]["sides"][:1] for r in adapt(name)]
    side_changes = [r["seed"] for r, a, b in zip(group[old], starts[old], starts[new]) if a and b and a != b]
    movement = paired(group, old, new, strict)
    match = paired({k: adapt(k) for k in (old, new)}, old, new, lambda sel: sel["matched_win"])
    drops = paired(group, old, new, lambda o: o["dropped"])
    tests = (movement, match)
    benefit = all(len(d["gained"])-len(d["lost"]) >= 5 for d in tests)
    return dict(**movement, selected=match, drops=drops, changed_first=side_changes,
                supported=benefit and not drops["gained"] if not new.endswith("reverse") else None)


def development(root, cal, folder=None):
    archive = root/"hands-development.jsonl.gz"
    group = load(folder, DEV_ROBOT, DEVELOP) if folder else review.collect(read(archive))
    scores = check(group, DEV_ROBOT, DEVELOP, cal[DEV_ROBOT])
    expected = dict(settings=cal, methods=list(METHODS), test=list(TEST), dev=review.digest(group),
                    scores=scores, comparisons=[comparison(group, k, j) for k, j in [
                        ("single", "parked"), ("follow", "parked"), ("parked", "reverse"), ("parked", "axis")]])
    if folder:
        save_rows(archive, review.packed(group))
        save(root/"hands-policy.json", expected)
    else:
        require(expected == read_json(root/"hands-policy.json"), "Changed discovery data or policy")
    print("Development", {k: (v["strict"], v["left_first"], v["right_first"]) for k, v in scores.items()})
    return expected, group


def order_sensitivity(group, scores):
    """Undispatched or mixed batches never earn credit for order-invariant hand choice."""
    counts = {}
    for k, j in zip(PRESENTATIONS[::2], PRESENTATIONS[1::2]):
        same, different, missing = [], [], []
        for a, b in zip(group[k], group[j]):
            if a["outcome"]["started_in_goal"]:
                continue
            x, y = (hands.selection(r)["sides"][:1] for r in (a, b))
            bucket = missing if not x or not y else same if x == y else different
            bucket.append(a["seed"])
        counts[k] = dict(same=same, different=different, missing=missing,
                         min_wins=min(scores[u]["matched_wins"] for u in (k, j)),
                         wins=sum(scores[u]["matched_wins"] for u in (k, j)),
                         drops=sum(scores[u]["drops"] for u in (k, j)),
                         rejected=sum(scores[u]["calls"]-scores[u]["valid"] for u in (k, j)))
    return counts


def layouts(root, cal, folder=None):
    _, original = development(root, cal)
    names = PRESENTATIONS[2:]
    archive = root/"layout-development.jsonl.gz"
    if folder:
        new = load(folder, DEV_ROBOT, DEVELOP, names)
    else:
        new = review.collect(read(archive))
    require(tuple(new) == names, "Unexpected development conditions")
    group = {k: original[k] for k in PRESENTATIONS[:2]} | new
    scores = check(group, DEV_ROBOT, DEVELOP, cal[DEV_ROBOT], PRESENTATIONS)
    expected = dict(settings=cal, methods=list(PRESENTATIONS), test=list(ORDER_TEST), dev=review.digest(group),
                    scores=scores, order=order_sensitivity(group, scores))
    if folder:
        save_rows(archive, review.packed(new))
        save(root/"layout-policy.json", expected)
    else:
        require(expected == read_json(root/"layout-policy.json"), "Changed presentation discovery rows")
    print("Development comparisons", expected["order"])
    return expected, new


def report(data, frozen):
    require(list(data) == list(ROBOTS), "Missing Push robot")
    rows, changes, bias = [], {}, {}
    for robot, group in data.items():
        scores = check(group, robot, frozen["test"], frozen["settings"][robot], frozen["methods"])
        rows.extend(dict(robot=robot, method=k, **metrics) for k, metrics in scores.items())
        pairs = [("single", "parked"), ("follow", "parked"), ("parked", "reverse"), ("parked", "axis")]
        if "order" in frozen:
            pairs = [("parked", "lines"), ("reverse", "lines_reverse"), ("lines", "paths"),
                     ("lines_reverse", "paths_reverse")]
            order = order_sensitivity(group, scores)
            control = order["parked"]
            for k in ("lines", "paths"):
                v = order[k]
                v["supported"] = (v["min_wins"] >= control["min_wins"]+4 and v["wins"] >= control["wins"] and
                                  v["drops"] <= control["drops"] and len(v["same"]) >= len(control["same"])+8)
            bias[robot] = order
        changes[robot] = [comparison(group, k, j) for k, j in pairs]
        if bias:
            for diff in changes[robot]:
                del diff["supported"]
    results = dict(changes=changes, policy=fingerprint(frozen), records={k: review.digest(g) for k, g in data.items()})
    if bias:
        results["order"] = bias
    return table(rows), results


def replay(job):
    from rcl.sim import Humanoid
    robot, method, rows, cal, pixels = job
    conf = options(cal, method)
    with Humanoid("push", robot, rows[0]["seed"], **conf) as sim:
        for row in rows:
            hands.audit(row, robot, row["seed"], method, conf, sim, pixels)
    del sim
    gc.collect()
    return len(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("fit", "seal", "confirm", "pack", "audit", "replay"))
    p.add_argument("--model", type=Path)
    p.add_argument("--folder", type=Path)
    p.add_argument("--layouts", action="store_true", help="Compare both orders of the revised interfaces")
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--pixels", action="store_true")
    p.add_argument("--workers", type=int, default=2)
    args = p.parse_args()
    os.environ.setdefault("MUJOCO_GL", "egl")
    root = args.root
    study = "layout" if args.layouts else "hands"
    args.folder = args.folder or Path("runs")/study
    cal = settings(root)
    if args.mode == "fit":
        args.folder.mkdir(exist_ok=args.resume, parents=True)
        with Inference(args.model) as agent:
            for name in (PRESENTATIONS[2:] if args.layouts else METHODS):
                generate(agent, args.folder, DEV_ROBOT, name, DEVELOP, cal[DEV_ROBOT])
        return
    fit = layouts if args.layouts else development
    frozen, dev = fit(root, cal, args.folder if args.mode == "seal" else None)
    methods, test = frozen["methods"], frozen["test"]
    if args.mode == "seal":
        return
    if args.mode == "confirm":
        args.folder.mkdir(exist_ok=args.resume, parents=True)
        with Inference(args.model) as agent:
            for robot in ROBOTS:
                for name in methods:
                    generate(agent, args.folder, robot, name, test, cal[robot])
    archive = root/(study+".jsonl.gz")
    if args.mode in ("confirm", "pack"):
        data = {r: load(args.folder, r, test, methods) for r in ROBOTS}
        csv, summary = report(data, frozen)
        save_rows(archive, (row for group in data.values() for row in review.packed(group)))
        save(root/(study+".json"), summary)
        with (root/(study+".csv")).open("x") as f:
            f.write(csv)
        print(csv)
        return
    records = {}
    for pair in read(archive):
        records.setdefault(pair["row"]["robot"], []).append(pair)
    data = {name: review.collect(rows) for name, rows in records.items()}
    csv, summary = report(data, frozen)
    require(csv == (root/(study+".csv")).read_text() and summary == read_json(root/(study+".json")), "Report drift")
    print(csv)
    if args.mode == "replay":
        jobs = [(robot, name, rows[i:i+12], cal[robot], args.pixels)
                for robot, group in [(DEV_ROBOT, dev), *data.items()] for name, rows in group.items()
                for i in range(0, len(rows), 12)]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            print(sum(pool.map(replay, jobs)), "hand-choice episodes replayed")


if __name__ == "__main__":
    main()
