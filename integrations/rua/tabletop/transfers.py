"""RUA writes the exact sources. The client checks every pair on fresh measurements."""

import hashlib
import json
import math
from collections import Counter

from rcl import handling, projection, references, script
from rcl.adapter import Adapter
from rcl.compact import catalog
from rcl.conformance import check_catalog, check_tree
from rcl.language import RCLError
from rcl.transfer import MAX_PAIRS, dispatch, prepare

from .. import reconsider
from ..contact import choices
from ..contact.fetch_evidence import check_profile
from ..contact.fetch_limits import preflight
from ..contact.inference import checkpoint, rgb_digest
from ..contact.push import repeated
from ..operator import mm
from ..plan import Replay, execute
from ..report import require
from ..rsi import fingerprint
from . import (
    bindings,
    drafts,
    evidence,
    lessons,
    menus,
    patterns,
    prefixes,
    registration,
    spelling,
    tasks,
    trials,
    updates,
)

METHODS = ("separate", "pair", "plan")
SCRIPTS = ("lines", "stages", "moves")
GUARDED = ("column", "preflight", "access")
REFERENCES = ("linked", "attributes", "aliases")
LEARNED = lessons.METHODS+lessons.FILTERED+("per_move",)+patterns.METHODS
PROGRAMS = menus.METHODS+LEARNED+bindings.METHODS+spelling.METHODS+prefixes.METHODS+reconsider.ALL
REGISTERED = REFERENCES+drafts.METHODS+PROGRAMS+updates.ALL+tuple(spelling.BY_ID)
COLUMNS = GUARDED+PROGRAMS+updates.ALL+tuple(spelling.BY_ID)
BASE = """Operate the simulated gripper with RCL. Read the requested order and colors from the instruction.
Inspect the camera image. The labels beside cubes and pads are their IDs. Keep the same IDs when they move.
Return just one complete executable line. Do not include prose, quotes or code fences.
Each place opens the jaws and moves the gripper up 100 mm. Once finished choose the listed wait."""
SEPARATE = """Copy one line from RCL. Pick lifts a cube. Place delivers a held cube to a target and lets go."""
PAIR = """Copy one line from RCL. A transfer picks up one cube and places it on the specified target."""
PLAN = """Write one tool.transfer call for the requested sequence of moves in order.
Arguments alternate between a cube ID and a target ID, separated by commas. Use bare, lowercase IDs.
Each pair picks up its cube and places it on that target. Use at most max_pairs pairs in one call.
For example, tool.transfer(x,r,y,s) moves x to r then y to s. Those four IDs are fictional."""
IDLE = """Copy the one available wait_ms call exactly. Include its number and parentheses. No other text."""
WRITE = """Write an executable RCL program to operate a simulated robot. Use the original request and camera image.
Each letter names one cube or target. Read the color next to each ID. IDs stay with the objects.
Use bare lowercase IDs. One call per line. No comments or Markdown. Do not repeat the options.
After the requested moves finish the program with wait_remaining() on its own line.
Each transfer includes picking up the cube, lifting it, carrying it, releasing it and retreating 100 mm."""
STAGES = """Write two lines per transfer. Pick takes the cube ID. Place takes the target ID.
This example moves one fictional cube x to a fictional target r.
tool.pick(x)
tool.place(r)
wait_remaining()"""
MOVES = """Write one tool.transfer line per move. The first argument is the cube, the second its target.
This example moves one fictional cube x to a fictional target r.
tool.transfer(x,r)
wait_remaining()"""
LINKED = """You operate a tabletop gripper. Follow the user's requested colors and order.
Give the complete chronological RCL program, no explanation or code block.
Write ONE tool.transfer call with alternating cube,target pairs in order. Do not include extra parentheses.
Each pair lifts, carries, releases and retreats. You may move the same cube more than once.
Include the final moves from any temporary locations. Use only the IDs in the current observation.
on(x) is the target on top of cube x after x moves. Never move x to on(x).
Finish with wait_remaining() on its own line. If the task is already done, write only that wait.
Fictional example for moving x to r and y to s
tool.transfer(x,r,y,s)
wait_remaining()"""
TAGS = """You may also use @ followed by a unique color in place of a cube or target ID.
In a cube position it selects a cube. In a target position it selects a pad. Use only listed color tags."""
ACCESS = """blocked_by lists other cubes in the pickup column above each cube. Empty means none measured.
A cube placed on another prevents picking up the lower cube. Move a support before putting a load on it.
If a projected conflict is reported, no part of that program ran. Check actual attempts before retrying."""


def profile(method):
    settings = trials.profile(["menu"])
    if method in COLUMNS:
        column = dict(radius_m=.040, height_m=.125)
        settings["handling"] = dict(settings["handling"], pickup_column=column)
    return settings


def limit(method):
    return MAX_PAIRS if method == "plan" or method in SCRIPTS+REGISTERED+GUARDED else 1


def offers(tree, slots, method):
    scene = tree["scene"]
    common = choices.options(tree, catalog(tree), [])
    calls = {g["calls"][0].split("(")[0]: g["calls"] for g in common}
    free = [*calls.get("tool.pick", []), *calls.get("tool.place", [])]
    waits = calls.get("wait_ms", [])
    if method == "separate":
        return free+waits, 0, 0
    options, ms = [], 0
    for names in choices.identifiers("sweep", scene["objects"]):
        source = f"tool.transfer({names})"
        try:
            plan = prepare(source, tree, slots=slots)
        except RCLError:
            continue
        options.append(source)
        ms = plan.preview()["planned_ms"]
    if not options:
        return calls.get("tool.place", [])+waits, 0, 0
    n = min(limit(method), slots//2, scene["remaining_ms"]//ms)
    return options+waits, n, ms


def prompt(tree, text, history, slots, method, prior=()):
    if method in reconsider.ALL:
        return spelling.revise_prompt(tree, text, history, slots, method, prior)
    if method in updates.ALL:
        return updates.prompt(tree, text, history, slots, method, prior)
    if method in prefixes.METHODS:
        return prefixes.prompt(tree, text, history, slots, method)
    if method in spelling.METHODS or method in spelling.BY_ID:
        return spelling.prompt(tree, text, history, slots, method)
    if method in bindings.METHODS:
        return bindings.prompt(tree, text, history, slots, method)
    if method in menus.METHODS:
        return menus.prompt(tree, text, history, slots, method)
    if method in REGISTERED:
        return linked_prompt(tree, text, history, slots, method)
    if method == "lines":
        return prompt(tree, text, history, slots, "separate")
    if method in ("stages", "moves")+GUARDED:
        return script_prompt(tree, text, history, slots, method)
    require(method in METHODS, "Unknown transfer guide")
    calls, capacity, ms = offers(tree, slots, method)
    if len(calls) == 1 and calls[0].startswith("wait_ms("):
        return IDLE, calls[0]
    s = tree["scene"]
    points = s["objects"]
    def group(role):
        return {key: mm(v["position_m"]) for key, v in sorted(points.items()) if v["role"] == role}
    grip = next(n for n in tree["nodes"] if n["role"] == "gripper")
    data = dict(instruction=text, remaining_ms=s["remaining_ms"], slots_left=slots, cubes_mm=group("object"),
                targets_mm=group("target"), tool_mm=mm(s["sites"]["tool"]["position_m"]),
                jaw_gap_mm=round(1000*grip["state"]["gap_m"], 1), previous=history)
    if method == "plan" and capacity:
        data.update(max_pairs=capacity, ms_per_pair=ms, wait=calls[-1])
        guide, suffix = PLAN, ""
    else:
        guide = PAIR if capacity else SEPARATE
        suffix = "\nRCL\n"+"\n".join(calls)
    return BASE+"\n"+guide, json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)+suffix


def script_prompt(tree, text, history, slots, method):
    _, capacity, ms = offers(tree, slots, "plan")
    if not capacity:
        return prompt(tree, text, history, slots, "plan")
    scene = tree["scene"]
    def points(role):
        return {k: mm(v["position_m"]) for k, v in sorted(scene["objects"].items()) if v["role"] == role}
    data = dict(instruction=text, cubes_mm=points("object"), targets_mm=points("target"),
                remaining_ms=scene["remaining_ms"], slots_left=slots, ms_per_transfer=ms,
                max_transfers=capacity, attempts=history)
    role = WRITE+"\n"+(MOVES if method == "moves" else STAGES)
    if method == "access":
        tool = next(n for n in tree["nodes"] if n["path"] == "tool")
        data["blocked_by"] = handling.pickup_access(tree, tool)
        role += "\n"+ACCESS
    return role, json.dumps(
        data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def linked_prompt(tree, text, history, slots, method):
    _, capacity, ms = offers(tree, slots, "plan")
    if not capacity:
        return prompt(tree, text, history, slots, "plan")
    scene = tree["scene"]
    data = dict(instruction=text, cubes={}, targets={}, max_pairs=capacity, ms_per_pair=ms,
                remaining_ms=scene["remaining_ms"], slots_left=slots, attempts=history)
    for key, point in sorted(scene["objects"].items()):
        parent = references.vertical(point)
        dest = data["cubes" if point["role"] == "object" else "targets"]
        item = dict(xyz_mm=mm(point["position_m"]))
        if parent:
            item["follows"] = parent
        if method != "linked" and "tags" in point:
            item["observed_tags"] = point["tags"]
        dest[f"on({parent})" if parent else key] = item
    role = LINKED+("\n"+TAGS if method == "aliases" else "")
    if method in patterns.METHODS:
        role = patterns.guide(role, method)
    elif method in LEARNED:
        role = lessons.guide(role, method, tree)
    if method in drafts.METHODS:
        revision = drafts.revision(data, method)
        if revision:
            role += "\n"+revision
    return role, json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def feedback(raw, result):
    if result["status"] == "previewed":
        return dict(program=raw, status="previewed", effect=result.get("effect"))
    error = result.get("error") or {}
    item = dict(program=raw, status=result["status"], error=error.get("code"),
                attempts=[[l["source"], l["receipt"]["status"]] for l in result["legs"] if "receipt" in l])
    if "blocked_by" in error or "occupied_by" in error:
        item.update({k: error[k] for k in ("pair", "target", "blocked_by", "occupied_by") if k in error})
    if "selected" in result:
        item.update(bound=result["bound"])
    return item


def flow(raw, tree, slots, method, index, prior=()):
    if method in reconsider.ALL:
        return spelling.revise_flow(raw, tree, slots, method, index, prior)
    if method in updates.ALL:
        return updates.flow(raw, tree, slots, method, index, prior)
    if method in prefixes.METHODS:
        return prefixes.flow(raw, tree, slots, method, index)
    if method in spelling.METHODS or method in spelling.BY_ID:
        return spelling.flow(raw, tree, slots, method, index)
    if method in bindings.METHODS:
        return bindings.flow(raw, tree, slots, method, index)
    if method in patterns.CALLS:
        return patterns.dispatch(raw, tree, slots, f"rua-{index}", method)
    if method in LEARNED:
        return lessons.dispatch(raw, tree, slots, f"rua-{index}", method)
    if method in menus.METHODS:
        return menus.flow(raw, tree, slots, method, index)
    if method in ("reread", "project") and index == 0:
        return drafts.propose(raw, tree, slots, method)
    if method in REGISTERED:
        return references.dispatch(raw, tree, slots, f"rua-{index}", tags=method == "aliases")
    if method in ("preflight", "access"):
        return projection.dispatch(raw, tree, slots, f"rua-{index}")
    if method in SCRIPTS or method == "column":
        return script.dispatch(raw, tree, slots, f"rua-{index}")
    # The separate control reserves no client-level pair syntax.
    return dispatch(raw, tree, slots, f"rua-{index}", max_pairs=0 if method == "separate" else limit(method))


def episode(world, render, agent, task, seed, method, color, images=None, *, shared=False):
    from .world import Driver, Recorder
    log = Recorder(world, "shared" if shared else task, seed)
    observed = registration.observe(render, color) if method in REGISTERED else None
    driver = Driver(log.start, log.step, registration=observed, **profile(method))
    host = Adapter(driver)
    text = (updates.instruction(task, world.spec, method) if method in updates.ALL
            else tasks.instruction(task, world.spec))
    history, turns, slots = [], [], trials.LIMIT
    while slots and not repeated(history) and not updates.done(method, turns):
        tree = host.observe()
        if not tree["scene"]["remaining_ms"]:
            break
        check_tree(tree)
        check_catalog(tree, host.catalog())
        png = render(color=color)
        rgb = rgb_digest(png)
        if images and not (images/(rgb+".png")).exists():
            (images/(rgb+".png")).write_bytes(png)
        role, user = prompt(tree, text, history, slots, method, turns)
        generation = agent(role, user, png)
        raw = generation["raw"]
        result = execute(flow(raw, tree, slots, method, len(turns), turns),
                         lambda name, args: getattr(host, name)(**args))
        require(host.last_fault is None, "Driver failure")
        turns.append(dict(tree=tree, rgb=rgb, generation=generation, result=result, role_sha256=fingerprint(role),
                          user_sha256=hashlib.sha256(user.encode()).hexdigest()))
        history.append(feedback(raw, result))
        slots -= max(1, len(result["legs"]))
    end = host.observe()
    trace = log.finish(driver)
    row = dict(task=task, seed=seed, instruction=text, guide=method, color=color, turns=turns, end=end, trace=trace,
               operator=checkpoint(), outcome=tasks.score(task, world.spec, trace))
    if observed is not None:
        row["registration"] = observed
    if shared:
        row["fixture"] = "shared"
    return row


def audit(row, task, seed, method, color, *, world=None, render=None, frames=None, shared=False):
    fixture = "shared" if shared else task
    require(row.get("fixture", task) == fixture, "Wrong tabletop fixture")
    spec = tasks.layout(fixture, seed)
    text = updates.instruction(task, spec, method) if method in updates.ALL else tasks.instruction(task, spec)
    require((row["task"], row["seed"], row["instruction"], row["guide"], row["color"], row["operator"]) ==
            (task, seed, text, method, color, checkpoint()), "Unexpected transfer trial")
    params = profile(method)
    require(("registration" in row) == (method in REGISTERED), "Wrong observation mode")
    observed = row.get("registration")
    if method in REGISTERED:
        require(observed["rgb"] == row["turns"][0]["rgb"] and
                set(observed["samples"]) == set(tasks.CUBES) | (set(spec["targets"]) & {"base", "p", "q", "spare"}),
                "Unbound image samples")
        if not color:
            require(not registration.labels(observed), "Unexpected tags in the neutral control")
    host = None
    if world is not None:
        from .world import Driver, Recorder
        log = Recorder(world, fixture, seed, frames=frames)
        if observed is not None and render:
            require(registration.observe(render, color) == observed, "Image registration drift")
        driver = Driver(log.start, log.step, registration=observed, **params)
        host = Adapter(driver)
    history, states, slots = [], [], trials.LIMIT
    tree = row["turns"][0]["tree"]
    check_tree(tree)
    require(tree["scene"]["tick"] == 0, "Wrong initial tick")
    if host:
        require(dict(host.observe(), snapshot=tree["snapshot"]) == tree, "Different reset")
    for i, t in enumerate(row["turns"]):
        prior = row["turns"][:i]
        require(tree == t["tree"] and slots > 0 and tree["scene"]["remaining_ms"] > 0
                and not repeated(history) and not updates.done(method, prior), "Missing observation or extra decision")
        role, user = prompt(tree, text, history, slots, method, prior)
        if render:
            require(rgb_digest(render(color=color)) == t["rgb"], "Camera mismatch")
        gen = t["generation"]
        require(t["role_sha256"] == fingerprint(role) and hashlib.sha256(user.encode()).hexdigest() ==
                t["user_sha256"] and len(bytes.fromhex(t["rgb"])) == 32 and
                0 < gen["output_tokens"] <= row["operator"]["budget"] and gen["input_tokens"] > 0 and
                0 <= gen["seconds"] < math.inf, "Changed operator input or budget")
        replay = Replay(tree, t["result"], host, preflight)
        result = execute(flow(gen["raw"], tree, slots, method, i, prior), replay)
        require(result == t["result"], "Changed plan, preview or status")
        states.append(dict(tree=tree))
        states.extend(dict(tree=leg["after"]) for leg in result["legs"] if "after" in leg)
        history.append(feedback(gen["raw"], result))
        slots -= max(1, len(result["legs"]))
        tree = replay.tree
    require(tree == row["end"] and slots >= 0 and
            (not slots or not tree["scene"]["remaining_ms"] or repeated(history)
             or updates.done(method, row["turns"])), "Invalid stop")
    evidence.check_trace(dict(row, turns=states), spec)
    for t in states:
        check_profile(t["tree"], params, robot="tabletop")
    if host:
        require(host.last_fault is None and log.finish(driver) == row["trace"], "Trajectory mismatch")


def metrics(rows):
    turns = [t for r in rows for t in r["turns"]]
    obs = [r["outcome"] for r in rows]
    results = [t["result"] for t in turns]
    def recovered(row):
        failed = False
        for t in row["turns"]:
            result = t["result"]
            if result["status"] == "previewed":
                continue
            if result["status"] != "succeeded":
                failed = True
            elif failed and any(l["receipt"]["reports"] for l in result["legs"]):
                return row["outcome"]["strict"]
        return False
    counts = Counter((a.get("error") or {}).get("code", "ok") for a in results)
    extra = {}
    if rows[0].get("guide") in drafts.METHODS:
        proposed = [r["turns"] for r in rows if r["turns"][0]["result"]["status"] == "previewed"]
        extra = dict(drafts=len(proposed),
                     revised=sum(t[0]["generation"]["raw"] != t[1]["generation"]["raw"] for t in proposed))
    return dict(n=len(rows), strict=sum(o["strict"] for o in obs), first=sum(o["first"] for o in obs),
                wrong_first=sum(bool(o["lifts"]) and not o["first"] for o in obs), no_lift=sum(not o["lifts"] for o in obs),
                order=sum(o["order"] for o in obs), stages=sum(o["stages"] for o in obs),
                required=sum(o["required"] for o in obs), finished=sum(o["stages"] == o["required"] for o in obs),
                stable_pair=sum(o["stable"] == 2 for o in obs), clear=sum(o["clear"] for o in obs),
                drops=sum(o["dropped"] for o in obs), calls=len(turns),
                batches=sum("receipt" in leg for a in results for leg in a["legs"]),
                plans=sum(a["preview"] is not None for a in results),
                rejected=sum(a["status"] == "rejected" for a in results),
                partial=sum(a["preview"] is not None and a["status"] != "succeeded" and
                            any("receipt" in leg for leg in a["legs"]) for a in results),
                recovered=sum(map(recovered, rows)), errors=dict(counts),
                **{k: sum(t["generation"][k] for t in turns) for k in ("input_tokens", "output_tokens")}, **extra)
