"""RUA selects one registered destination at a time in a 20 second stock Maze episode."""

import hashlib
import itertools
import json
import math

from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.conformance import check_catalog, check_tree

from ..contact.inference import checkpoint, rgb_digest
from ..contact.push import repeated
from ..operator import mm, receipt
from ..report import require
from ..rsi import fingerprint

LIMIT = 6
IDS = tuple(itertools.permutations("abc"))
PALETTE = tuple(itertools.permutations(("red", "yellow", "blue")))
ZH = dict(red="红", yellow="黄", blue="蓝")

ROLE = """Operate a simulated humanoid via compact RCL. Write your next batch only, no explanation.
Use only listed calls. A point argument is an unquoted lowercase letter on a colored tag in the overhead camera.
The tag's small dot is its registered destination. Use the colors in the instruction, not alphabetical order.
The simulation pauses for a new observation after each batch. Newlines run calls sequentially.
Use default times or a final argument ending in ms. Time must be on the 20ms grid.
A batch cannot exceed 10000ms or the remaining time. Use wait_ms(N) to hold for N milliseconds.
Use the measured body position to judge travel. Hand and body endpoints can be different."""
HINTS = {
    "single": "Write exactly one call per observation. For example wait_ms(400) is one call.",
    "points": "Select a full named call from the options. Each displayed option is independent.",
    "memory": "Keep track of visited IDs using the measured arrival history. Choose the next requested color.",
    "base": "For locomotion use a base action when available. Hand motion alone can leave the feet behind.",
    "clock": "When the requested route is complete, hold the last target until timeout.",
    "legend": "Identify each colored label by reading its letter inside the circle.",
}


def role(edits=()):
    return "\n".join([ROLE]+[HINTS[k] for k in edits])


def registration(seed):
    """Cross six name permutations and six color permutations with two languages."""
    pair = seed//2
    ids = IDS[pair % 6]
    colors = PALETTE[(5*pair+pair//6) % 6]
    palette = dict(zip(ids, colors))
    if seed % 2:
        request = ("按"+"、".join(ZH[c] for c in colors)+"的顺序走到三个彩色路标，全程别碰墙。"
                   "最后留在终点，直到计时结束。")
    else:
        request = ("Walk to the "+", then the ".join(colors)+" marker in order. "
                   "Avoid the walls. Remain at the last marker until time expires.")
    return ids, palette, request


def view(tree, menu, text, history, edits=()):
    s = tree["scene"]
    ids = sorted(s["objects"])
    calls = {}
    for path, call in sorted(menu["calls"].items()):
        name = path.rpartition(".")[2]
        part = "body" if name in ("go", "go_mm") else "hand"
        entry = dict(endpoint=part, ms=call["ms"])
        if name == "reach":
            entry["effect"] = "move the hand, with whole-body support"
        if name == "go":
            entry["effect"] = "move the body origin to a marked location on the ground"
        if "points" in edits:
            if call["args"] != ["id"]:
                continue
            entry["options"] = [f"{path}({v})" for v in ids]
        calls[call["signature"]] = entry
    data = dict(instruction=text, ids=ids, available_calls=calls, body_mm=mm(s["body_origin_m"]),
                hand_mm=mm(s["sites"]["left.hand"]["position_m"]), remaining_ms=s["remaining_ms"],
                decisions_left=LIMIT-len(history), previous=history[-2:])
    if "clock" in edits:
        data["max_batch_ms"] = min(10000, s["remaining_ms"])
        data["longest_hold"] = f'wait_ms({data["max_batch_ms"]})'
    if "memory" in edits:
        # Only positions measured at RCL boundaries. No ground-truth maze progress.
        path = []
        for h in history:
            if "body_m" not in h:
                continue
            for name in ids:
                if math.dist(h["body_m"][:2], s["objects"][name]["position_m"][:2]) <= 0.35:
                    if not path or path[-1] != name:
                        path.append(name)
        data["arrived_at"] = path
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def feedback(raw, value, edits=()):
    result = dict(program=raw, **receipt(value))
    if "memory" in edits:
        for report in value.get("reports", []):
            if report["action"]["op"] == "go" and report["actual"]:
                result["body_m"] = report["actual"]
    return result


def episode(env, robot, seed, agent, method, params, edits=(), images=None):
    from .camera import overhead
    from .maze import Driver, Recorder

    labels, palette, text = registration(seed)
    record = Recorder(env, robot, seed)
    driver = Driver(record.u, robot, labels, record.apply, params)
    host = Adapter(driver)
    system = role(edits)
    turns, history = [], []
    with overhead(record.u) as camera:
        for i in range(LIMIT):
            tree = host.observe()
            if not tree["scene"]["remaining_ms"] or repeated(history):
                break
            menu = host.catalog()
            check_tree(tree)
            check_catalog(tree, menu)
            png = camera(driver.points, palette, color=method != "gray")
            digest = rgb_digest(png)
            if images and not (images/(digest+".png")).exists():
                (images/(digest+".png")).write_bytes(png)
            user = view(tree, menu, text, history, edits)
            reply = agent(system, user, png)
            raw = reply["raw"]
            check = host.check(tree["snapshot"], raw, syntax=COMPACT, preview=True)
            turn = dict(tree=tree, rgb=digest, user_sha256=hashlib.sha256(user.encode()).hexdigest(),
                        generation=reply, check=check)
            if check["status"] == "valid":
                turn["receipt"] = host.run(f"rua-{i}", tree["snapshot"], raw, syntax=COMPACT)
                require(host.last_fault is None, "Maze driver fault")
            history.append(feedback(raw, turn.get("receipt", check), edits))
            turns.append(turn)
    return dict(seed=seed, robot=robot, method=method, system=fingerprint(system),
                operator=checkpoint(), instruction=text, turns=turns, end=host.observe(), outcome=record.outcome())
