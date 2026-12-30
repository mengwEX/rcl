"""Live and replayed RUA trials at the fork. Compare frozen plans with live sign lookup."""

import hashlib
import json
import math
from contextlib import contextmanager

from rcl import visit
from rcl.adapter import Adapter
from rcl.compact import catalog
from rcl.conformance import check_tree
from rcl.language import compile_rcl

from ..contact.inference import checkpoint, rgb_digest
from ..contact.push import repeated
from ..plan import Replay, execute
from ..report import require
from ..rsi import fingerprint
from . import cue, junction, routes, trials
from .deadline import UPDATES

METHODS = ("raw", "guard", "index", "visit")
REVISIONS = ("tokens", "scoped", "advice", "combined")
ADVISED = ("advice", "combined")
UPDATE = UPDATES["refresh"]
INDEX = """observed_signs lists the color tags currently measured at each ID. Use the current IDs.
A sign change can interrupt a route. Resume from the last verified arrival with the remaining visits only."""
VISIT = """Operate the simulated humanoid using RCL. Walk to the requested colors in order.
Write one body.visit call using the observed color tags in request order. Use @ before each color.
Separate the tags with commas. Write the whole call, without quotes, explanations or Markdown.
The robot checks the current sign for each tag at the start of that leg. Each leg takes 6000 ms.
After all requested visits use the remaining hold in a new turn."""


def prompt(method, tree, text, history, slots, *, advice=""):
    """No variant, target sequence, reward, stage, future lamp value or scorer is available here."""
    if method in cue.METHODS:
        return cue.prompt(method, tree, text, history, slots)
    system = routes.current_role(tree, True, UPDATE)
    user = routes.message(tree, text, history, slots, True, UPDATE)
    if system == routes.IDLE or method in ("raw", "guard"):
        return system, user
    data = json.loads(user)
    s = tree["scene"]
    data["observed_signs"] = {k: v.get("tags", []) for k, v in sorted(s["objects"].items())}
    if method == "index":
        system += "\n"+INDEX
    elif method == "visit" or method in REVISIONS:
        system = VISIT
        data["available_calls"] = {
            "body.visit(@color1,@color2,...)": dict(min_tags=1, max_tags=min(slots, s["remaining_ms"]//6000),
                                                    ms_per_tag=6000),
            **{k: v for k, v in data["available_calls"].items() if k.startswith("wait_ms(")}}
        if method in ("tokens", "scoped", "combined"):
            data["visit_arguments"] = visit.options(tree, slots=slots)
        if method in ("scoped", "combined"):
            del data["ids"], data["observed_signs"]
        if method in ADVISED:
            require(advice, "A frozen interface note is required")
            system += "\n"+advice
    else:
        raise ValueError("Unknown junction guide")
    return system, json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def flow(method, raw, tree, slots, i):
    if method in cue.METHODS:
        return cue.flow(method, raw, tree, slots, i)
    request = f"rua-{i}"
    if (method == "visit" or method in REVISIONS) and "body.visit" in raw:
        return visit.dispatch(raw, tree, slots, request)
    return routes.dispatch(raw, tree, slots, True, request)


def device(record, robot, seed, params, method, vision):
    from .junction_sim import Junction
    labels = junction.signs(seed)[0]
    return Junction(record, robot, labels, params["controller"], [x/1000 for x in params["offset_mm"]],
                    vision, publish=method != "raw")


@contextmanager
def open_session(env, robot, seed, variant, params, method, color, *, replay=None, frames=None):
    from .camera import overhead
    from .junction_sim import Recorder, Signs
    record = Recorder(env, seed, frames)
    with overhead(record.u) as camera:
        def paint(tick):
            if method in cue.METHODS:
                return cue.lights(seed, variant, tick, hidden=method in cue.HIDDEN)
            return junction.lights(seed, variant, tick)
        reader = Signs(camera if replay is None else None, paint, color=color, replay=replay)
        driver = device(record, robot, seed, params, method, reader)
        yield Adapter(driver), reader, record


def episode(env, agent, robot, seed, variant, params, method, color, images=None, *, advice=""):
    text = cue.request(seed) if method in cue.METHODS else junction.request(seed)
    turns, history, slots = [], [], trials.LIMIT
    with open_session(env, robot, seed, variant, params, method, color) as (host, reader, record):
        while slots and not repeated(history):
            tree = host.observe()
            if not tree["scene"]["remaining_ms"]:
                break
            role, user = prompt(method, tree, text, history, slots, advice=advice)
            png = reader.png
            rgb = rgb_digest(png)
            if images and not (images/(rgb+".png")).exists():
                (images/(rgb+".png")).write_bytes(png)
            gen = agent(role, user, png)
            raw = gen["raw"]
            result = execute(flow(method, raw, tree, slots, len(turns)),
                             lambda name, args: getattr(host, name)(**args))
            require(host.last_fault is None, "Junction driver fault")
            history.append(cue.feedback(method, tree, raw, result) if method in cue.METHODS
                           else routes.feedback(raw, result))
            turns.append(dict(tree=tree, generation=gen, rgb=rgb, role_sha256=fingerprint(role),
                              user_sha256=hashlib.sha256(user.encode()).hexdigest(), result=result))
            slots -= max(1, len(result["legs"]))
        final = host.observe()
        outcome = record.outcome()
        readings = reader.log
    return dict(seed=seed, variant=variant, robot=robot, instruction=text, method=method, color=color,
                **({"advice": advice} if advice else {}),
                operator=checkpoint(), calibration=fingerprint(params), turns=turns,
                end=final, signs=readings, outcome=outcome,
                score=junction.score(outcome, junction.exit_index(seed, variant)))


def check_frame(row, tree, seen):
    check_tree(tree)
    scene = tree["scene"]
    tick = scene["tick"]
    index = str(tick)
    seen.add(index)
    signs = row["signs"][index]
    samples = signs["samples"]
    labels = junction.signs(row["seed"])[0]
    require(len(bytes.fromhex(signs["rgb"])) == 32 and sorted(samples) == sorted(labels), "Missing lamps")
    tags = junction.observed(samples)
    require(row["color"] or not tags, "Neutral lamps supplied a color label")
    expected = {}
    for k, (x, y) in zip(labels, junction.POINTS):
        expected[k] = dict(role="target", position_m=[x, y, 1.])
        if row["method"] != "raw" and k in tags:
            expected[k]["tags"] = tags[k]
    require(scene["objects"] == expected and tree["robot"] == row["robot"]+"-junction"
            and scene["tick_ms"] == junction.TICK and catalog(tree)["calls"]["body.go"]["ms"] == 6000,
            "Changed landmarks, tags or clock")
    return signs["rgb"]


def audit(row, robot, seed, variant, params, method, color, *, host=None):
    text = cue.request(seed) if method in cue.METHODS else junction.request(seed)
    require((row["robot"], row["seed"], row["variant"], row["method"], row["color"]) ==
            (robot, seed, variant, method, color) and row["instruction"] == text and
            row["operator"] == checkpoint() and row["calibration"] == fingerprint(params), "Changed trial setup")
    tree = row["turns"][0]["tree"]
    if host:
        require(dict(host.observe(), snapshot=tree["snapshot"]) == tree, "Changed reset")
    require(tree["scene"]["tick"] == 0 and tree["scene"]["remaining_ms"] == 20000, "Invalid initial clock")
    slots, history, frames = trials.LIMIT, [], set()
    for i, t in enumerate(row["turns"]):
        require(tree == t["tree"] and slots > 0 and tree["scene"]["remaining_ms"] > 0 and not repeated(history),
                "Inconsistent call history")
        require(t["rgb"] == check_frame(row, tree, frames), "Changed input image")
        role, user = prompt(method, tree, text, history, slots, advice=row.get("advice", ""))
        gen = t["generation"]
        require(t["role_sha256"] == fingerprint(role) and
                hashlib.sha256(user.encode()).hexdigest() == t["user_sha256"] and
                0 < gen["output_tokens"] <= checkpoint()["budget"] and gen["input_tokens"] > 0 and
                0 <= gen["seconds"] < math.inf, "Changed model call")
        raw = gen["raw"]
        replay = Replay(tree, t["result"], host)
        result = execute(flow(method, raw, tree, slots, i), replay)
        require(t["result"] == result, "Changed travel program")
        tick = tree["scene"]["tick"]
        for leg in result["legs"]:
            if "after" in leg:
                check_frame(row, leg["after"], frames)
                end = leg["after"]["scene"]["tick"]
                for step in compile_rcl(leg["check"]["canonical"])["steps"][:-1]:
                    ms = step["wait_ms"] if "wait_ms" in step else max(a["ms"] for a in step["do"])
                    tick += ms//junction.TICK
                    if tick < end:
                        frames.add(str(tick))
                tick = end
        history.append(cue.feedback(method, tree, raw, result) if method in cue.METHODS
                       else routes.feedback(raw, result))
        slots -= max(1, len(result["legs"]))
        tree = replay.tree
    require(tree == row["end"] and slots >= 0 and frames == set(row["signs"]) and
            (not slots or not tree["scene"]["remaining_ms"] or repeated(history)), "Wrong final state")
    out = row["outcome"]
    end = out["ticks"]
    samples = out["samples"]
    finished = out["terminated"] or out["truncated"]
    times = list(range(50, end+1, 50))+([end] if finished and end % 50 else [])
    require(end == tree["scene"]["tick"] and 0 <= end <= 1000 and out["truncated"] == (end == 1000) and
            tree["scene"]["remaining_ms"] == (0 if finished else 20000-20*end) and
            [s["tick"] for s in samples] == times and len(out["last"]) == min(end, 50) and
            (not end or out["last"][-1] == tree["scene"]["body_origin_m"][:2]) and
            0 <= out["wall_ticks"] <= end and len(bytes.fromhex(out["trace_sha256"])) == 32 and
            row["score"] == junction.score(out, junction.exit_index(seed, variant)), "Changed physical score")


def replay(env, row, params, pixels, frames=None):
    args = (row["robot"], row["seed"], row["variant"], params, row["method"], row["color"])
    with open_session(env, *args, replay=None if pixels else row["signs"], frames=frames) as (host, reader, record):
        audit(row, *args, host=host)
        require(host.last_fault is None and reader.log == row["signs"] and row["outcome"] == record.outcome(),
                "Physical or sign registration drift")
