"""Live RUA on a two-object workbench with no access to the evaluation process."""

import argparse
import hashlib
import os
from pathlib import Path

from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.conformance import check_catalog, check_tree

from ..contact import cards, choices
from ..contact.fetch_improve import save_record
from ..contact.fetch_trials import feedback
from ..contact.inference import Inference, checkpoint, rgb_digest
from ..contact.push import repeated
from ..report import require
from ..rsi import fingerprint, read_json
from .tasks import TASKS, instruction, score

LIMIT = 18
DEVELOP = tuple((task, 12800+i*32+s) for i, task in enumerate(TASKS) for s in range(32))
CONFIRM = tuple((task, 14080+i*64+s) for i, task in enumerate(TASKS) for s in range(64))
NOTES = ("names", "clock", "literals", "contact")
VISION = ("Read cube and pad colors from the image using their neutral ID labels. Cubes are 50 mm wide. "
          "The reported positions refer to their centers. IDs stay with their objects.")
PROFILE = dict(clamp=True, approach=dict(clearance_m=0.070, segments_ms=[440, 240]),
               defaults=dict(move=240, reach=560, curl=120))


def profile(edits):
    if not edits:
        return PROFILE
    require(list(edits) == ["sequence"] or edits[0] == "menu", "Unknown interface")
    return dict(PROFILE, handling=choices.TABLE, quoted_names=True)


def role(edits):
    if "menu" in edits:
        return choices.system(edits[1:])+"\n"+VISION
    return cards.system(NOTES)+"\n"+VISION


def message(tree, menu, text, history, edits):
    if "menu" in edits:
        return choices.view(tree, menu, text, history, LIMIT, edits[1:])
    return cards.view(tree, menu, text, history, LIMIT, NOTES)


def episode(world, render, agent, task, seed, *, edits=(), color=True, images=None):
    from .world import Driver, Recorder
    log = Recorder(world, task, seed)
    driver = Driver(log.start, log.step, **profile(edits))
    host = Adapter(driver)
    text = instruction(task, world.spec)
    system = role(edits)
    history, turns = [], []
    for i in range(LIMIT):
        tree = host.observe()
        if not tree["scene"]["remaining_ms"] or repeated(history):
            break
        menu = host.catalog()
        check_tree(tree)
        check_catalog(tree, menu)
        png = render(color=color)
        rgb = rgb_digest(png)
        if images and not (images/(rgb+".png")).exists():
            (images/(rgb+".png")).write_bytes(png)
        user = message(tree, menu, text, history, edits)
        generation = agent(system, user, png)
        raw = generation["raw"]
        snap = tree["snapshot"]
        check = host.check(snap, raw, syntax=COMPACT, preview=True)
        turn = dict(tree=tree, rgb=rgb, generation=generation, check=check,
                    user_sha256=hashlib.sha256(user.encode()).hexdigest())
        if check["status"] == "valid":
            turn["receipt"] = host.run(f"rua-{i}", snap, raw, syntax=COMPACT)
            require(host.last_fault is None, "Device fault")
        history.append(feedback(raw, turn.get("receipt", check)))
        turns.append(turn)
    end = host.observe()
    trace = log.finish(driver)
    return dict(task=task, seed=seed, instruction=text, edits=list(edits), color=color,
                system=fingerprint(system), operator=checkpoint(), turns=turns,
                end=end, trace=trace, outcome=score(task, world.spec, trace))


def generate(folder, agent, trials, *, edits=(), color=True):
    from .camera import camera
    from .evidence import audit
    from .world import World
    folder.mkdir(parents=True, exist_ok=True)
    images = folder.parent/"images"
    images.mkdir(exist_ok=True)
    rows = []
    world = World()
    with camera(world) as render:
        for task, seed in trials:
            path = folder/f"{task}-{seed}.json"
            if not path.exists():
                save_record(path, episode(world, render, agent, task, seed, edits=edits, color=color, images=images))
            row = read_json(path)
            audit(row, task, seed, edits, color)
            rows.append(row)
            o = row["outcome"]
            print(folder.name, task, seed, len(row["turns"]), o["used"], o["lifts"], o["stages"],
                  o["stable"], int(o["strict"]), flush=True)
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", type=Path)
    p.add_argument("--folder", type=Path, required=True)
    p.add_argument("--resume", action="store_true")
    args = p.parse_args()
    args.folder.mkdir(parents=True, exist_ok=args.resume)
    os.environ.setdefault("MUJOCO_GL", "egl")
    with Inference(args.model) as agent:
        generate(args.folder/"base", agent, DEVELOP)


if __name__ == "__main__":
    main()
