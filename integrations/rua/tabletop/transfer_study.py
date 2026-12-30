"""Paired trials of two separate calls, a single transfer and RUA-written multi-pair plans."""

import argparse
import os
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
from pathlib import Path

from ..contact import review
from ..contact.evidence import paired
from ..contact.fetch_improve import save_record
from ..contact.inference import Inference
from ..report import read, require, table
from ..rsi import fingerprint, read_json, save, save_rows
from . import menus, study, transfers
from .calibration import ROOT
from .completion import completion, loads
from .tasks import TASKS
from .trials import DEVELOP, LIMIT

CONFIRM = tuple((task, 24960+i*64+j) for i, task in enumerate(TASKS) for j in range(64))
METHODS = {k: k for k in transfers.METHODS}


def generate(agent, folder, name, method, split, *, shared=False):
    from .camera import camera
    from .world import World
    files, images = folder/name, folder/"images"
    files.mkdir(parents=True, exist_ok=True)
    images.mkdir(exist_ok=True)
    color = name != "gray"
    world = World()
    with camera(world) as render:
        for task, seed in split:
            file = files/f"{task}-{seed}.json"
            if not file.exists():
                save_record(file, transfers.episode(world, render, agent, task, seed, method, color, images,
                                                    shared=shared))
            r = read_json(file)
            transfers.audit(r, task, seed, method, color, shared=shared)
            o = r["outcome"]
            print(name, task, seed, len(r["turns"]), o["used"], loads(r["trace"])[0], o["stages"],
                  o["stable"], int(o["strict"]), flush=True)


def check(group, methods, split):
    require(list(group) == list(methods), "Missing or extra transfer guide")
    for name, rows in group.items():
        require([(r["task"], r["seed"]) for r in rows] == list(split), "Wrong transfer split")
        for r in rows:
            transfers.audit(r, r["task"], r["seed"], methods[name], name != "gray")
    verify_views(group)


def verify_views(group):
    """Registration enriches the tree. Require identical pixels, coordinates, roles and all other state."""
    if "routine" in group or "filtered" in group or "named" in group:
        for rows in zip(*(group[k] for k in ("attributes", *transfers.LEARNED) if k in group)):
            turns = [r["turns"][0] for r in rows]
            require(len({t["user_sha256"] for t in turns}) == 1, "Different initial scene descriptions")
            if "attributes" in group:
                require(turns[0]["role_sha256"] == turns[1]["role_sha256"], "Changed preflight control")
    if "column" in group:
        controls = [k for k in ("stages", "column", "preflight") if k in group]
        for rows in zip(*(group[k] for k in controls)):
            for key in ("user_sha256", "role_sha256", "rgb"):
                require(len({r["turns"][0][key] for r in rows}) == 1, "Different first pickup prompts")
    if "indexed" in group:
        for records in zip(*(group[k] for k in menus.METHODS)):
            literal, indexed, reverse = [r["turns"][0] for r in records]
            require(literal["user_sha256"] == indexed["user_sha256"] and
                    indexed["role_sha256"] == reverse["role_sha256"], "Menu contrast changed")
            require(menus.menu(indexed["tree"], LIMIT, "indexed").calls ==
                    menus.menu(reverse["tree"], LIMIT, "reverse").calls[::-1], "Menu order drift")
    if not any(r.get("registration") for rows in group.values() for r in rows):
        return review.verify_views(group)

    def physical(r):
        t = r["turns"][0]
        s = t["tree"]["scene"]
        points = {k: {key: value for key, value in v.items() if key not in ("anchor", "tags")}
                  for k, v in s["objects"].items()}
        turn = dict(rgb=t["rgb"], tree=dict(scene=dict(s, objects=points)))
        return dict(seed=r["seed"], instruction=r["instruction"], turns=[turn])
    review.verify_views({k: [physical(r) for r in rows] for k, rows in group.items()})
    evidence = [[r["registration"] for r in rows] for name, rows in group.items()
                if name != "gray" and "registration" in rows[0]]
    require(all(items == evidence[0] for items in evidence), "Different measured tags on identical images")
    if "reread" in group and "project" in group:
        names = [k for k in ("attributes", "reread", "project") if k in group]
        for rows in zip(*(group[k] for k in names)):
            for key in ("user_sha256", "role_sha256", "rgb"):
                require(len({r["turns"][0][key] for r in rows}) == 1, "Different initial draft inputs")
            for r in rows[-2:]:
                a, b = r["turns"][:2]
                require(a["result"]["status"] == "previewed" and a["tree"] == b["tree"] and
                        a["rgb"] == b["rgb"] and not a["result"]["legs"], "Motion during review")


def metrics(group, rows):
    if "column" in group or "indexed" in group or "routine" in group:
        return monitored(rows)
    return transfers.metrics(rows)


def monitored(rows):
    result = transfers.metrics(rows)
    detail = [completion(r) for r in rows]
    for key in ("multi_load", "multi_load_ticks", "strict_wait", "clean_wait"):
        result[key] = sum(t[key] for t in detail)
    return result


def selection(group):
    scores = {k: metrics(group, rows) for k, rows in group.items()}

    def rank(k):
        s = scores[k]
        return (s.get("multi_load", 0), -s["strict"], s["drops"], s["calls"], s["output_tokens"], s["input_tokens"], k)
    return min(scores, key=rank), scores


def development(root, folder=None, *, stem="transfer", methods=METHODS, test=CONFIRM, reference=None):
    archive, policy = root/f"{stem}-development.jsonl.gz", root/f"{stem}-policy.json"
    if folder is None:
        group = review.collect(read(archive))
    else:
        group = study.load(folder, methods, DEVELOP)
    check(group, methods, DEVELOP)
    full = {**(reference or {}), **group}
    require(len(full) == len(group)+len(reference or {}), "Duplicate development control")
    verify_views(full)
    best, scores = selection(full)
    variants = {k: k for k in reference or {}}
    variants.update(methods)
    frozen = dict(scores=scores, selected=best, arms=dict(variants, gray=variants[best]),
                  test=[list(s) for s in test], records=review.digest(group))
    if reference:
        frozen["control"] = review.digest(reference)
    if folder is None:
        require(frozen == read_json(policy), "Changed development runs, selection or split")
    else:
        save_rows(archive, review.packed(group))
        save(policy, frozen)
    print("Development", {k: s["strict"] for k, s in scores.items()}, "selected", best)
    return frozen, group


def compare(groups, old, new):
    result = study.compare(groups, old, new)
    if old != "gray":
        a, b = [transfers.metrics(groups[k]) for k in (old, new)]
        result["cost_only"] = bool(b["strict"] >= 12 and b["calls"] <= .75*a["calls"] and
                                   not result["lost"] and not result["drops"]["gained"] and
                                   b["output_tokens"] <= a["output_tokens"])
        result["supported"] |= result["cost_only"]
    if "indexed" in groups and old in menus.METHODS and new in menus.METHODS:
        def first(row):
            return row["turns"][0]["result"].get("bound")
        result["changed_first_choice"] = [a["seed"] for a, b in zip(groups[old], groups[new]) if first(a) != first(b)]
    if "column" in groups or "indexed" in groups or "routine" in groups:
        by_seed = {k: [dict(seed=r["seed"], outcome=completion(r)) for r in groups[k]] for k in (old, new)}
        conflict = paired(by_seed, old, new, lambda o: o["multi_load"])
        result["multi_load"] = conflict
        result["fewer_conflicts"] = (len(conflict["lost"]) >= 3 and not conflict["gained"]
                                     and not result["drops"]["gained"] and not result["lost"])
        result["supported"] &= not conflict["gained"]
    return result


def report(groups, policy, split=CONFIRM, pairs=None):
    check(groups, policy["arms"], split)
    summary = []
    for name, rows in groups.items():
        for task in (*TASKS, "all"):
            part = [r for r in rows if task == "all" or r["task"] == task]
            item = dict(method=name, task=task, **metrics(groups, part))
            if "project" in groups:
                item.setdefault("drafts", 0)
                item.setdefault("revised", 0)
            summary.append(item)
    if pairs is None:
        pairs = [("separate", "pair"), ("separate", "plan"), ("pair", "plan")]
    pairs = [*pairs, ("gray", policy["selected"])]
    return table(summary), dict(policy=fingerprint(policy), records=review.digest(groups),
                                changes=[compare(groups, *pair) for pair in pairs])


def replay(job):
    from .camera import camera
    from .world import World
    rows, pixels = job
    world = World()
    with (camera(world) if pixels else nullcontext()) as render:
        for r in rows:
            transfers.audit(r, r["task"], r["seed"], r["guide"], r["color"], world=world, render=render,
                            shared=r.get("fixture") == "shared")
    return len(rows)


def run(args, stem="transfer", methods=METHODS, split=CONFIRM, pairs=None, reference=None):
    os.environ.setdefault("MUJOCO_GL", "egl")
    root = args.root
    if args.mode == "fit":
        args.folder.mkdir(parents=True, exist_ok=args.resume)
        with Inference(args.model) as agent:
            for name, method in methods.items():
                generate(agent, args.folder, name, method, DEVELOP)
        return
    policy, dev = development(root, args.folder if args.mode == "seal" else None,
                              stem=stem, methods=methods, test=split, reference=reference)
    if args.mode == "seal":
        return
    if args.mode == "confirm":
        args.folder.mkdir(parents=True, exist_ok=args.resume)
        with Inference(args.model) as agent:
            for name, method in policy["arms"].items():
                generate(agent, args.folder, name, method, split)
    archive = root/f"{stem}.jsonl.gz"
    if args.mode in ("confirm", "pack"):
        group = study.load(args.folder, policy["arms"], split)
        csv, results = report(group, policy, split, pairs)
        save_rows(archive, review.packed(group))
        save(root/f"{stem}.json", results)
        with (root/f"{stem}.csv").open("x") as stream:
            stream.write(csv)
        print(csv)
        return
    group = review.collect(read(archive))
    csv, results = report(group, policy, split, pairs)
    require(csv == (root/f"{stem}.csv").read_text() and results == read_json(root/f"{stem}.json"),
            "Transfer report mismatch")
    print(csv)
    if args.mode == "replay":
        jobs = [(rows[i:i+10], args.pixels) for block in (dev, group) for rows in block.values()
                for i in range(0, len(rows), 10)]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            print(sum(pool.map(replay, jobs)), "transfer episodes replayed")


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("fit", "seal", "confirm", "pack", "audit", "replay"))
    p.add_argument("--folder", type=Path, default=Path("runs/transfer"))
    p.add_argument("--model", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--workers", type=int, default=2)
    p.add_argument("--pixels", action="store_true")
    p.add_argument("--root", type=Path, default=ROOT)
    return p


if __name__ == "__main__":
    run(parser().parse_args())
