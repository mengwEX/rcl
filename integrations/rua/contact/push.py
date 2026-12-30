"""Let RUA operate an unmodified HumanoidBench Push episode without a reference."""

import argparse
import hashlib
import json
import os
from pathlib import Path

from rcl.compact import COMPACT
from rcl.conformance import check_catalog, check_tree

from ..operator import mm
from ..rsi import fingerprint, read_json, save
from .inference import Inference, checkpoint, rgb_digest

LIMIT = 5

SYSTEM = """You operate a simulated robot with compact RCL. Output only your next executable batch.
Use only listed calls. Use the exact part names. No explanation, Markdown, variables or comments.
XYZ positions are in world millimetres. Use unquoted IDs and bare numbers. Use a newline between calls.
A final optional duration inside a call must include ms. Do not exceed the time remaining.
reach(id) targets the named point. reach_mm(x,y,z) uses a world point. offset_mm(id,dx,dy,dz)
adds a world displacement to a named point. move_mm uses a positive length in the robot frame.
For example, left.hand.offset_mm(p,0,-40,30,1200ms) uses a fictional point p.
A hand motion alone does not imply object motion. Plan from the latest object positions.
After a batch you will observe again. Use the new observation to correct errors."""

TYPED = SYSTEM+"""
move_mm takes exactly one direction word (up, down, left, right, forward or back) and one distance.
Example: left.hand.move_mm(up,40,800ms). For a relative XYZ vector use offset_mm on a named point.
For a horizontal push, first aim to the side of the object away from the destination.
Move across the object toward the destination at object height. Observe before trying again.
Reconsider a program that was rejected or did not help. Use only the next short batch."""

STROKE = TYPED+"""
When available, sweep(object,target) is a horizontal stroke. It approaches from behind the object,
lowers the tool and moves it toward the target. Supply only the two point IDs. It must run alone.
Example with fictional IDs: left.hand.sweep(p,q)
Only the observed object position tells you if the stroke worked. Use a new stroke if needed."""

GUIDES = {"plain": SYSTEM, "typed": TYPED, "stroke": STROKE}
NOMINAL = dict(approach_m=0.23, stop_m=0.10, lift_m=0.14, offset_m=[0, 0, 0.04],
               plane_tolerance_m=0.03, segments_ms=[300, 1000, 500, 1300])


def instruction(seed):
    return ("请用左手把桌面的 box 推到 goal。先绕到箱子背向目标的一侧再推，观察结果，必要时调整位置继续推。不要把箱子推下桌。"
            if seed % 2 else
            "Use the left hand to push box to goal on the table. Approach the side opposite the goal, "
            "push, observe the result and reposition for another push if needed. Keep the box on the table.")


def view(tree, menu, request, history, edits=()):
    s = tree["scene"]
    state = dict(instruction=request,
                 calls_ms={v["signature"]: v["ms"] for v in menu["calls"].values()},
                 tick_ms=s["tick_ms"], remaining_ms=s["remaining_ms"],
                 calls_left=LIMIT-len(history),
                 table_height_mm=900, object_size_mm=[200]*3,
                 left_hand_mm=mm(s["sites"]["left.hand"]["position_m"]),
                 objects_mm={k: mm(o["position_m"]) for k, o in s["objects"].items()},
                 previous=history[-2:])
    if "single" in edits:
        state["must_run_alone_with_no_other_calls"] = [
            v["signature"] for v in menu["calls"].values() if v.get("batch") == "alone"]
    if "clock" in edits:
        state["calls_ms"] = {v["signature"]: v["ms"] for v in menu["calls"].values()
                             if v.get("timing") != "fixed" or v["ms"] <= s["remaining_ms"]}
        state["fixed_duration_calls"] = [v["signature"] for v in menu["calls"].values()
                                         if v.get("timing") == "fixed" and v["ms"] <= s["remaining_ms"]]
    return json.dumps(state, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def feedback(raw, result):
    return dict(program=raw, status=result["status"], error=result.get("error"),
                elapsed_ms=result.get("elapsed_ms", 0),
                hand_error_mm=[round(r["error"]*1000, 2) for r in result.get("reports", []) if r["unit"] == "m"])


def repeated(history):
    return (len(history) >= 2 and history[-1]["status"] == "rejected"
            and history[-1] == history[-2])


def episode(sim, agent, seed, images=None, guide="plain", edits=(), *, interface=None):
    from rcl.sim.camera import capture
    sim.reset(seed)
    turns, history = [], []
    if interface is None:
        request, system = instruction(seed), GUIDES[guide]
        def build(tree, menu, request, history):
            return view(tree, menu, request, history, edits)
        stop = "repeat" in edits
    else:
        request, system, build = interface
        stop = True
    for i in range(LIMIT):
        tree = sim.observe()
        if not tree["scene"]["remaining_ms"] or (stop and repeated(history)):
            break
        menu = sim.catalog()
        check_tree(tree)
        check_catalog(tree, menu)
        rgb = capture(sim)
        digest = rgb_digest(rgb)
        if images:
            frame = images/(digest+".png")
            if not frame.exists():
                frame.write_bytes(rgb)
        user = build(tree, menu, request, history)
        generation = agent(system, user, rgb)
        raw = generation["raw"]
        check = sim.check(tree["snapshot"], raw, syntax=COMPACT, preview=True)
        item = dict(tree=tree, rgb=digest, user_sha256=hashlib.sha256(user.encode()).hexdigest(),
                    generation=generation, check=check)
        if check["status"] == "valid":
            item["receipt"] = sim.run(f"rua-{i}", tree["snapshot"], raw, syntax=COMPACT)
        history.append(feedback(raw, item.get("receipt", check)))
        turns.append(item)
    return dict(seed=seed, robot=sim.robot, instruction=request, operator=checkpoint(),
                system=fingerprint(system), turns=turns, end=sim.observe(), outcome=sim.episode.summary())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", type=Path)
    p.add_argument("--folder", type=Path, required=True)
    p.add_argument("--robot", choices=("h1hand", "h1"), default="h1hand")
    p.add_argument("--start", type=int, default=9000)
    p.add_argument("--count", type=int, default=4)
    p.add_argument("--guide", choices=GUIDES, default="plain")
    p.add_argument("--calibration", type=Path)
    p.add_argument("--resume", action="store_true")
    args = p.parse_args()
    os.environ.setdefault("MUJOCO_GL", "egl")
    from rcl.sim import Humanoid
    args.folder.mkdir(parents=True, exist_ok=args.resume)
    images = args.folder/"images"
    images.mkdir(exist_ok=args.resume)
    if args.guide == "stroke":
        spec = read_json(args.calibration) if args.calibration else NOMINAL
    else:
        if args.calibration:
            p.error("A sweep calibration requires --guide stroke")
        spec = None
    with Inference(args.model) as agent, Humanoid("push", args.robot, args.start, sweep=spec) as sim:
        for seed in range(args.start, args.start+args.count):
            path = args.folder/f"{seed}.json"
            if path.exists() and args.resume:
                row = read_json(path)
                if (row["system"] != fingerprint(GUIDES[args.guide]) or row["robot"] != sim.robot or row["seed"] != seed
                        or row["instruction"] != instruction(seed) or row["operator"] != checkpoint()):
                    raise ValueError("Unexpected existing record")
            else:
                row = episode(sim, agent, seed, images, args.guide)
                save(path, row)
            o = row["outcome"]
            print(seed, len(row["turns"]), o["ticks"], o["hand_contact_ticks"], o["passed"],
                  round(o["initial_m"], 3), round(o["final_m"], 3), o["dropped"], flush=True)


if __name__ == "__main__":
    main()
