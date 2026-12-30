"""Check Fetch inputs, preflight, receipts, hold phase, outcome and optional MuJoCo replay."""

import math
from collections import Counter

from rcl.adapter import Adapter
from rcl.compact import catalog
from rcl.profiles import ARM_PROFILE, CONTACT_PROFILE

from ..report import require
from . import fetch_trials
from .evidence import audit_turns, usage
from .fetch_limits import preflight
from .push import repeated


def check_trace(r):
    trace = r["trace"]
    ticks, used, target = trace["ticks"], trace["used"], trace["goal"]
    require(len(ticks) == 50 and used == r["end"]["scene"]["tick"], "Clock mismatch")
    for i, tick in enumerate(ticks):
        action = tick["action"]
        require(len(action) == 4 and all(-1 <= x <= 1 for x in action), "Invalid Fetch action")
        require(len(tick["contact"]) == 2 and all(type(v) is bool for v in tick["contact"]),
                "Invalid bilateral contact flags")
        for name, size in (("hand", 3), ("block", 3), ("fingers", 2)):
            require(len(tick[name]) == size and all(map(math.isfinite, tick[name])), "Invalid measurement")
        distance = math.dist(tick["block"], target)
        require(tick["success"] == (distance < 0.05) and tick["reward"] == -float(distance > 0.05),
                "Reported reward or target region drift")
        if r["task"] != "pick":
            require(action[3] == 0, "Blocked gripper received jaw commands")
        if i >= used:
            require(action[:3] == [0, 0, 0], "Unrequested translation after last batch")
            if r["task"] == "pick" and i > 0:
                # Recover the absolute jaw demand from consecutive measured gaps and controls.
                goal = action[3]+sum(ticks[i-1]["fingers"])/2
                if i == used and used >= 2:
                    old = ticks[i-1]["action"][3]+sum(ticks[i-2]["fingers"])/2
                    require(abs(old-goal) < 1e-7, "New jaw demand after dispatch")
                if i > max(used, 1):
                    prev = ticks[i-1]["action"][3]+sum(ticks[i-2]["fingers"])/2
                    require(abs(prev-goal) < 1e-7, "New jaw demand during hold")
    for tree in [t["tree"] for t in r["turns"]]+[r["end"]]:
        scene = tree["scene"]
        t = scene["tick"]
        require(scene["tick_ms"] == 40 and 0 <= t <= used and scene["remaining_ms"] == (50-t)*40,
                "Incorrect observation clock")
        require(scene["objects"]["goal"]["position_m"] == target, "Moving goal")
        require(scene["objects"]["block"]["position_m"] == (ticks[t-1]["block"] if t else trace["start"]),
                "Wrong object position")
        if t:
            require(scene["sites"]["tool"]["position_m"] == ticks[t-1]["hand"], "Wrong tool position")
            if r["task"] == "pick":
                grip = next(n["state"] for n in tree["nodes"] if n["role"] == "gripper")
                gap = sum(ticks[t-1]["fingers"])
                require(grip["fraction"] == min(1., max(0., 1-gap/0.1)), "Wrong closure")
                if "gap_m" in grip:
                    require(grip["gap_m"] == min(0.1, max(0., gap)), "Wrong aperture")
    require(fetch_trials.outcome(r["task"], trace) == r["outcome"], "Fetch result mismatch")


def check_profile(tree, profile, *, robot="fetch"):
    require(tree["robot"] == robot and tree["profile"] ==
            (CONTACT_PROFILE if profile.get("clamp") else ARM_PROFILE), "Wrong Fetch profile")
    nodes = {n["path"]: n for n in tree["nodes"]}
    require(tree.get("quoted_names") == profile.get("quoted_names") and
            nodes["tool"].get("handling") == profile.get("handling"), "Changed compact capabilities")
    expected = {"body", "tool"} | ({"tool.gripper"} if profile.get("gripper", True) else set())
    require(set(nodes) == expected, "Wrong nodes")
    path = nodes["tool"]["actions"].get("path", {})
    for key in ("approach", "sweep"):
        require(path.get(key) == profile.get(key), "Geometry drift")
    require(("clamp" in nodes.get("tool.gripper", {}).get("actions", {})) ==
            profile.get("clamp", False), "Unexpected clamp")
    for node in nodes.values():
        for op, cap in node["actions"].items():
            require(cap.get("default_ms") == profile.get("defaults", {}).get(op), "Changed default")


def audit_row(r, task, guide, fit, edits=(), env=None, pixels=False, frames=None, language=None):
    from .fetch_improve import settings
    profile = settings(task, guide, fit, edits) or dict(gripper=task == "pick")
    require(r.get("language") == language, "Unexpected instruction language")
    variant = r["seed"] if language is None else ("en", "zh").index(language)
    text = fetch_trials.request(task, variant, r["trace"]["start"], r["trace"]["goal"])
    require((task, guide, text) == (r["task"], r["guide"], r["instruction"]), "Wrong task or instruction")
    check_trace(r)
    for tree in [turn["tree"] for turn in r["turns"]]+[r["end"]]:
        check_profile(tree, profile)
    host = camera = None
    if env is not None:
        from .fetch import Driver, Recorder, image
        log = Recorder(env, r["seed"], frames)
        driver = Driver(log.start, log.step, **profile)
        host = Adapter(driver)
        if pixels:
            def camera():
                return image(env)

    def message(tree, history):
        return fetch_trials.message(guide, tree, catalog(tree), text, history, edits)

    audit_turns(r, fetch_trials.role(guide, edits), fetch_trials.LIMIT, message, fetch_trials.feedback,
                repeated, host, camera, preflight=preflight)
    if host is not None:
        require(log.finish(driver) == r["trace"], "Control, measurement, reward or hold mismatch")


def metrics(rows):
    eligible = [r for r in rows if r["outcome"]["initial_m"] >= .05]
    wins = [r for r in eligible if r["outcome"]["strict"]]
    errors = Counter(t["receipt"]["error"]["code"] for r in rows for t in r["turns"]
                     if "error" in t.get("receipt", {}))
    return dict(episodes=len(rows), env_success=sum(r["outcome"]["success"] for r in rows),
                eligible=len(eligible), strict=len(wins), touched=sum(r["outcome"]["touched"] for r in eligible),
                lifted=sum(r["outcome"]["lifted"] for r in eligible),
                held_high=sum(r["outcome"]["high"] for r in wins) if rows[0]["task"] == "pick" else 0,
                high_targets=sum(r["outcome"]["high"] for r in eligible) if rows[0]["task"] == "pick" else 0,
                drops=sum(r["outcome"]["dropped"] for r in eligible),
                mean_final_mm=round(1000*sum(r["outcome"]["final_m"] for r in eligible)/len(eligible), 3),
                later_wins=sum(sum("receipt" in t for t in r["turns"]) > 1 for r in wins),
                motion_failures=dict(errors), **usage(rows))


def replay_chunk(chunk):
    from .fetch import environment
    task, guide, fit, edits, rows, pixels = chunk
    with environment(task) as env:
        for r in rows:
            try:
                audit_row(r, task, guide, fit, edits, env, pixels)
            except (ValueError, KeyError) as exc:
                raise ValueError(f"{task} {guide} seed {r['seed']}: {exc}") from exc
    return len(rows)
