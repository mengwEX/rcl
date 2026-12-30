"""RUA operates the lever via the public catalog and RGB. No task grades enter observation."""

import hashlib
import json

from rcl.adapter import Adapter
from rcl.compact import COMPACT, catalog
from rcl.conformance import check_catalog, check_tree
from rcl.press import report

from ..contact.evidence import verify_turn
from ..contact.inference import checkpoint, rgb_digest
from ..contact.push import repeated
from ..report import require
from ..rsi import fingerprint
from . import echo, guides, numbered, panel
from .signals import HIGH, LOW, TICK

LIMIT = numbered.TURN_LIMIT
BASE = """You operate the simulated switch using compact RCL. Read the colored lights from the image.
Return only executable RCL. Do not add Markdown, quotes or comments.
Use the exact advertised switch ID, and hold times as bare integers. Do not add ms to an argument.
One press includes approach and release. Send at most 10000 ms in one response. Each response gets a fresh view.
Use one RCL call per line. To wait, copy the listed wait_ms call exactly."""
LINES = """For a new panel issue the two presses in order. Copy one call per light on a separate line.
If both lights have the same color, write that same call twice. Wait only after completing all four presses."""
END = """Operate the RCL timer. When done, copy the wait_ms command. Return exactly one line of RCL."""
METHODS = ("plain", "lines")
MEMORY = echo.ALL+numbered.ALL


def scenario(method):
    if method in numbered.ALL:
        return numbered
    return echo if method in echo.ALL else panel


def prompt(tree, text, history, method, light_sample=None):
    scene = tree["scene"]
    clock = dict(elapsed_ms=scene["tick"]*scene["tick_ms"], remaining_ms=scene["remaining_ms"])
    menu = catalog(tree)
    calls = []
    for name, spec in menu["calls"].items():
        if spec["op"] == "press":
            for k in spec["refs"]:
                for ms in spec["holds_ms"]:
                    calls.append(f"{name}({k},{ms})")
    data = dict(instruction=text, clock=clock, previous=history)
    wait = f'wait_ms({min(clock["remaining_ms"], 10000)})'
    if clock["elapsed_ms"] >= panel.OFF:
        if method in ("literal", "remaining"):
            return guides.COPY, "wait_remaining()" if method == "remaining" else wait
        return END, wait
    if method in guides.ALL:
        return guides.prompt(tree, text, clock, method, history, light_sample)
    require(method in METHODS, "Unknown panel guide")
    role = BASE if method == "plain" else BASE+"\n"+LINES
    return role, json.dumps(data, ensure_ascii=False, separators=(",", ":"))+"\nRCL\n"+"\n".join([*calls, wait])


def feedback(raw, reply):
    return dict(source=raw, status=reply["status"], error=reply.get("error"),
                measured_ms=[r["actual"] for r in reply.get("reports", [])])


def stop(history):
    return repeated(history) or (history and history[-1]["status"] in ("failed", "interrupted"))


def camera_view(render, tree, seed, branch, vision, task=panel):
    return render(task.lights(seed, branch, tree["scene"]["tick"], vision))


def request(tree, text, history, method, sample, prior):
    if method in MEMORY:
        return scenario(method).prompt(tree, text, history, method, sample, prior)
    return prompt(tree, text, history, method, sample)


def setup(env, robot, settings, seed, method, frames=None):
    from .device import Station
    cfg = settings[robot]
    return Station(env, robot, seed, cfg["pose"], lead=cfg["lead"], monitored=True, frames=frames,
                   series=method in guides.ALL+MEMORY, clock=method in guides.CLOCKS+MEMORY)


def episode(env, render, robot, settings, agent, method, vision, seed, branch, images=None):
    driver = setup(env, robot, settings, seed, method)
    host = Adapter(driver)
    history, turns = [], []
    task = scenario(method)
    text = task.instruction(seed)
    for i in range(LIMIT):
        tree = host.observe()
        if stop(history) or not tree["scene"]["remaining_ms"]:
            break
        check_catalog(tree, host.catalog())
        png = camera_view(render, tree, seed, branch, vision, task)
        rgb = rgb_digest(png)
        if images and not (images/(rgb+".png")).exists():
            (images/(rgb+".png")).write_bytes(png)
        lights = guides.sample(png) if method in guides.SENSED+MEMORY else None
        role, user = request(tree, text, history, method, lights, turns)
        gen = agent(role, user, png)
        raw = gen["raw"]
        source, rejection, binding = numbered.bind(tree, method, raw, lights, turns)
        check = rejection or host.check(tree["snapshot"], source, syntax=COMPACT, preview=True)
        turn = dict(rgb=rgb, tree=tree, generation=gen, check=check, user_sha256=hashlib.sha256(user.encode()).hexdigest(),
                    role=fingerprint(role), **binding)
        if lights is not None:
            turn["light_sample"] = lights
        if check["status"] == "valid":
            turn["receipt"] = host.run(f"rua-{i}", tree["snapshot"], source, syntax=COMPACT)
            require(not host.last_fault, "Station failure")
        turns.append(turn)
        history.append(feedback(raw, turn.get("receipt", check)))
    trace = driver.trace()
    return dict(seed=seed, robot=robot, branch=branch, instruction=text, operator=checkpoint(), method=method,
                vision=vision, turns=turns, end=host.observe(), trace=trace, outcome=task.outcome(seed, branch, trace))


def sensor(trace):
    active = False
    for v in trace["lever_rad"]:
        active = v > LOW if active else v >= HIGH
        yield active


def measured(turn, trace, samples):
    tree = turn["tree"]
    start = tree["scene"]["tick"]
    require(tree["scene"]["tick_ms"] == TICK and tree["scene"]["remaining_ms"] == (1000-start)*TICK,
            "Unexpected press clock")
    tool = next(n for n in tree["nodes"] if n["path"] == "left.hand")
    cap = tool["actions"]["press"]
    require(tool["state"]["switches"]["lever"] == samples[start] and cap["contact_window_ms"] == [100, 20],
            "Invalid switch state")
    if "receipt" not in turn:
        return
    from rcl.language import compile_rcl
    groups = compile_rcl(turn["check"]["canonical"])["steps"]
    receipt = turn["receipt"]
    offset, completed = 0, []
    for step, group in enumerate(groups):
        if offset == receipt["elapsed_ms"]:
            break
        if "wait_ms" in group:
            offset += group["wait_ms"]
            continue
        action, = group["do"]
        a = start+offset//TICK
        offset += action["ms"]
        b = start+offset//TICK+1
        expected = report(step, action, cap, TICK, dict(active_samples=samples[a:b],
                                                     contact_samples=trace["hand_contact"][a:b]))
        if receipt.get("error", {}).get("code") == "ABORTED" and offset == receipt["elapsed_ms"]:
            expected["status"] = "failed"
        require(expected["status"] == "succeeded" or offset == receipt["elapsed_ms"], "Action after bad press")
        completed.append(expected)
    require(completed == receipt["reports"] and offset == receipt["elapsed_ms"], "Switch feedback drift")
    if receipt["status"] == "succeeded":
        require(offset == turn["check"]["planned_ms"] and all(r["status"] == "succeeded" for r in completed),
                "Partial or failed press incorrectly acknowledged")


def audit(row, robot, settings, method, vision, seed, branch, *, env=None, render=None, frames=None):
    task = scenario(method)
    text = task.instruction(seed)
    require((row["robot"], row["method"], row["vision"], row["seed"], row["branch"], row["instruction"],
             row["operator"]) == (robot, method, vision, seed, branch, text, checkpoint()), "Changed scenario")
    trace, history = row["trace"], []
    samples = list(sensor(trace))
    require(1 <= len(row["turns"]) <= LIMIT and row["outcome"] == task.outcome(seed, branch, trace),
            "Changed trial length or grade")
    host = None
    if env:
        driver = setup(env, robot, settings, seed, method, frames=frames)
        host = Adapter(driver)
    snap, tick = row["turns"][0]["tree"]["snapshot"], 0
    for i, turn in enumerate(row["turns"]):
        tree = turn["tree"]
        require(not stop(history) and tree["scene"]["remaining_ms"] and tree["snapshot"] == snap
                and tree["scene"]["tick"] == tick, "Unexpected observation")
        observation = turn.get("light_sample")
        require(("light_sample" in turn) == (method in guides.SENSED+MEMORY), "Unexpected lamp sample")
        if method in guides.SENSED+MEMORY:
            require(observation["rgb"] == turn["rgb"], "Unbound lamp sample")
            if task.hidden(tick, vision):
                require(guides.readings(observation) == ["unknown"]*2, "Color in masked panel")
            if render:
                require(guides.sample(camera_view(render, tree, seed, branch, vision, task)) == observation,
                        "Lamp sample drift")
        role, user = request(tree, text, history, method, observation, row["turns"][:i])
        require(turn["role"] == fingerprint(role), "Changed instructions")
        def photo():
            return camera_view(render, tree, seed, branch, vision, task)
        def bind(current, raw):
            return numbered.bind(current, method, raw, observation, row["turns"][:i])
        snap, tick = verify_turn(turn, i, user, host, photo if render else None, bind=bind)
        measured(turn, trace, samples)
        history.append(feedback(turn["generation"]["raw"], turn.get("receipt", turn["check"])))
        if "receipt" not in turn:
            after = row["turns"][i+1]["tree"] if i+1 < len(row["turns"]) else row["end"]
            require(tree == after, "Rejection moved robot")
    end = row["end"]
    check_tree(end)
    require(end["snapshot"] == snap and end["scene"]["tick"] == tick == trace["ticks"]
            and (len(history) == LIMIT or stop(history) or not end["scene"]["remaining_ms"]), "Bad terminal state")
    if host:
        require(dict(host.observe(), snapshot=snap) == end and trace == driver.trace(), "Physical trace changed")
