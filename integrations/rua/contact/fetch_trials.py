"""Closed-loop RUA runs on stock Fetch episodes. Raw model text is the only action input."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path

from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.conformance import check_catalog, check_tree

from ..operator import mm, receipt
from ..report import require
from ..rsi import fingerprint, read_json, save
from . import cards, choices
from .inference import Inference, checkpoint, rgb_digest
from .push import repeated

LIMIT = 6
SETUP = """Operate a simulated arm. Output only the NEXT compact RCL batch, no prose or Markdown.
You have up to six decisions. The simulation pauses for each decision. Reobserve after a batch.
Use the listed calls and their exact names. Use newlines for sequential steps. No loops or variables.
Unquoted IDs denote world points in millimetres. Numbers are bare apart from the optional final duration,
which must be in ms on the 40ms grid. Omit it for the listed default. Do not exceed remaining_ms.
tool.reach(q,400ms) reaches a named point. tool.offset_mm(p,0,0,80,320ms) reaches 80 mm above p.
tool.move_mm(up,60,200ms) translates from the current position. Examples use fictional IDs p and q.
If available, tool.gripper.curl_pct(0) fully opens and tool.gripper.curl_pct(100) fully closes.
The gripper keeps its last command as you move. Only issue a listed action.
wait_ms(200) holds the current pose. Observe the actual block position before assuming success."""
GUIDES = {"plain": SETUP}
SPLITS = {"pick": (9600, 9616), "push": (9620, 9636), "slide": (9640, 9656)}


def request(task, seed, start, goal):
    if task == "pick":
        high = goal[2] > start[2]+0.005
        if seed % 2:
            return "请夹起桌上的 block，把它搬到 goal。" + ("在空中的目标点保持夹紧。" if high else
                                                        "在桌面目标点放下它并松开夹爪。")
        return "Pick up block and bring it to goal. " + ("Keep holding it at the raised target." if high else
                                                         "Set it down at the tabletop target and open the gripper.")
    if task == "push":
        return "用闭合的夹爪在桌面上把 block 推到 goal。" if seed % 2 else "Push block across the table to goal with the closed gripper."
    return "用闭合的夹爪击打 block，让它沿桌面滑到 goal。" if seed % 2 else "Strike block with the closed gripper so it slides to goal."


def view(tree, menu, text, history):
    scene = tree["scene"]
    data = dict(instruction=text, calls_ms={v["signature"]: v["ms"] for v in menu["calls"].values()},
                calls_left=LIMIT-len(history), remaining_ms=scene["remaining_ms"],
                tool_mm=mm(scene["sites"]["tool"]["position_m"]),
                points_mm={k: mm(v["position_m"]) for k, v in scene["objects"].items()})
    for node in tree["nodes"]:
        if node["role"] == "gripper":
            data["closed_percent"] = round(100*node["state"]["fraction"], 1)
    data["previous"] = history[-2:]
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def outcome(task, log, horizon=50):
    ticks = log["ticks"]
    require(len(ticks) == horizon and 0 <= log["used"] <= horizon, "Incomplete clock")
    start, goal = log["start"], log["goal"]
    last = ticks[-1]
    initial = math.dist(start, goal)
    touched = any(any(t["contact"]) for t in ticks)
    grasped = any(all(t["contact"]) for t in ticks)
    lifted = any(all(t["contact"]) and t["block"][2] > start[2]+0.04 for t in ticks)
    high = goal[2] > start[2]+0.005
    released = not any(last["contact"]) and sum(last["fingers"]) > 0.09
    held = all(last["contact"])
    dropped = any(t["block"][2] < start[2]-0.05 for t in ticks)
    final = math.dist(last["block"], goal)
    ok = bool(last["success"])
    strict = ok and touched and not dropped and initial >= 0.05 and log["used"] > 0
    if task == "pick":
        strict = strict and lifted and (held if high else released)
    return dict(initial_m=initial, final_m=final, best_m=min(math.dist(t["block"], goal) for t in ticks),
                success=ok, strict=strict, reward=sum(t["reward"] for t in ticks),
                high=high, touched=touched, grasped=grasped, lifted=lifted, held=held,
                released=released, dropped=dropped, used=log["used"])


def role(guide, edits=()):
    if guide == "menu":
        return choices.system(edits)
    return SETUP if guide == "plain" else cards.system(edits)


def message(guide, tree, menu, text, history, edits=()):
    if guide == "plain":
        return view(tree, menu, text, history)
    if guide == "menu":
        return choices.view(tree, menu, text, history, LIMIT, edits)
    return cards.view(tree, menu, text, history, LIMIT, edits)


def feedback(raw, value):
    return dict(program=raw, **receipt(value))


def episode(env, agent, seed, task, guide, images=None, *, profile=None, edits=(), frames=None, language=None):
    from .fetch import Driver, Recorder, image
    record = Recorder(env, seed, frames)
    driver = Driver(record.start, record.step, **(profile or dict(gripper=task == "pick")))
    system = role(guide, edits)
    sim = Adapter(driver)
    tree = sim.observe()
    points = tree["scene"]["objects"]
    variant = seed if language is None else ("en", "zh").index(language)
    text = request(task, variant, points["block"]["position_m"], points["goal"]["position_m"])
    history, turns = [], []
    for i in range(LIMIT):
        tree = sim.observe()
        if not tree["scene"]["remaining_ms"] or repeated(history):
            break
        menu = sim.catalog()
        check_tree(tree)
        check_catalog(tree, menu)
        png = image(env)
        digest = rgb_digest(png)
        if images and not (images/(digest+".png")).exists():
            (images/(digest+".png")).write_bytes(png)
        user = message(guide, tree, menu, text, history, edits)
        reply = agent(system, user, png)
        raw = reply["raw"]
        check = sim.check(tree["snapshot"], raw, syntax=COMPACT, preview=True)
        item = dict(tree=tree, rgb=digest, user_sha256=hashlib.sha256(user.encode()).hexdigest(),
                    generation=reply, check=check)
        if check["status"] == "valid":
            item["receipt"] = sim.run(f"rua-{i}", tree["snapshot"], raw, syntax=COMPACT)
            require(sim.last_fault is None, "Driver fault")
        history.append(feedback(raw, item.get("receipt", check)))
        turns.append(item)
    end = sim.observe()
    trace = record.finish(driver)
    row = dict(seed=seed, task=task, guide=guide, instruction=text, system=fingerprint(system),
               operator=checkpoint(), turns=turns, end=end, trace=trace, outcome=outcome(task, trace))
    if language is not None:
        row["language"] = language
    return row


def run(args):
    from .fetch import environment
    args.folder.mkdir(parents=True, exist_ok=args.resume)
    images = args.folder/"images"
    images.mkdir(exist_ok=args.resume)
    with Inference(args.model) as agent:
        for task in args.tasks:
            with environment(task) as env:
                for seed in range(*SPLITS[task]):
                    for guide in args.guides:
                        path = args.folder/f"{seed}-{guide}.json"
                        if not path.exists():
                            save(path, episode(env, agent, seed, task, guide, images))
                        r = read_json(path)
                        require(r["seed"] == seed and r["guide"] == guide and r["task"] == task
                                and r["system"] == fingerprint(GUIDES[guide]) and r["operator"] == checkpoint(),
                                "Different run")
                        o = r["outcome"]
                        print(task, seed, guide, len(r["turns"]), o["used"], o["touched"], o["lifted"],
                              o["success"], o["strict"], round(o["final_m"], 3), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", type=Path)
    p.add_argument("--folder", type=Path, required=True)
    p.add_argument("--tasks", nargs="+", choices=SPLITS, default=["pick", "push"])
    p.add_argument("--guides", nargs="+", choices=GUIDES, default=["plain"])
    p.add_argument("--resume", action="store_true")
    os.environ.setdefault("MUJOCO_GL", "egl")
    run(p.parse_args())
