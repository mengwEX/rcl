"""Portable input, geometry, clock and scoring audits with optional exact physics replay."""

import math

from rcl.adapter import Adapter
from rcl.compact import catalog
from rcl.profiles import CONTACT_PROFILE

from ..contact.evidence import audit_turns, usage
from ..contact.fetch_evidence import check_profile
from ..contact.fetch_limits import preflight
from ..contact.fetch_trials import feedback
from ..contact.push import repeated
from ..report import require
from .tasks import CUBES, HORIZON, TICK, instruction, layout, score, targets
from .trials import LIMIT, message, profile, role


def check_trace(row, spec):
    task, trace = row["task"], row["trace"]
    ticks, used, start = trace["ticks"], trace["used"], trace["start"]
    require(len(ticks) == HORIZON and used == row["end"]["scene"]["tick"], "Clock mismatch")
    require(start["objects"] == spec["initial"] and start["points"] == targets(task, spec, start["objects"]),
            "Initial layout drift")
    previous = start["gap"]
    jaw = max(0., min(.1, previous))/2
    for i, t in enumerate(ticks):
        action = t["action"]
        require(len(action) == 4 and all(-1 <= x <= 1 for x in action), "Invalid action")
        require(set(t["objects"]) == set(CUBES), "Unexpected object")
        for k in CUBES:
            require(len(t["touch"][k]) == 2 and all(type(v) is bool for v in t["touch"][k]) and
                    type(t["table"][k]) is bool and type(t["stack"]) is bool, "Invalid contacts")
            require(0 <= t["speed"][k] < math.inf, "Invalid speed")
        for v in [t["hand"], *t["objects"].values()]:
            require(len(v) == 3 and all(map(math.isfinite, v)), "Invalid point")
        require(math.isfinite(t["gap"]), "Invalid jaw")
        demand = action[3]+previous/2
        if i >= used:
            require(action[:3] == [0, 0, 0] and abs(demand-jaw) <= 1e-7, "Unrequested action during hold")
        previous, jaw = t["gap"], demand

    for tree in [t["tree"] for t in row["turns"]]+[row["end"]]:
        require(tree["profile"] == CONTACT_PROFILE and tree["robot"] == "tabletop", "Device mismatch")
        scene = tree["scene"]
        t = scene["tick"]
        require(scene["tick_ms"] == TICK and 0 <= t <= used and scene["remaining_ms"] == (HORIZON-t)*TICK,
                "Inconsistent clock")
        state = ticks[t-1] if t else start
        expected = state["objects"] | targets(task, spec, state["objects"])
        points = {k: dict(position_m=p, role="object" if k in CUBES else "target") for k, p in expected.items()}
        if "registration" in row:
            from .registration import annotate, labels
            annotate(points, labels(row["registration"]))
        require(scene["objects"] == points, "Incorrect references")
        require(scene["sites"]["tool"]["position_m"] == state["hand"], "Tool drift")
        gripper = next(n["state"] for n in tree["nodes"] if n["role"] == "gripper")
        require(gripper["gap_m"] == min(.1, max(0., state["gap"])) and
                gripper["fraction"] == min(1., max(0., 1-state["gap"]/.1)), "Gap drift")
    require(score(task, spec, trace) == row["outcome"], "Score mismatch")


def audit(row, task, seed, edits, color, *, world=None, render=None, frames=None):
    spec = layout(task, seed)
    text = instruction(task, spec)
    require((row["task"], row["seed"], row["instruction"], row["edits"], row["color"]) ==
            (task, seed, text, list(edits), color), "Wrong trial")
    check_trace(row, spec)
    for tree in [t["tree"] for t in row["turns"]]+[row["end"]]:
        check_profile(tree, profile(edits), robot="tabletop")
    host, photo = None, None
    if world is not None:
        from .world import Driver, Recorder
        record = Recorder(world, task, seed, frames=frames)
        driver = Driver(record.start, record.step, **profile(edits))
        host = Adapter(driver)
        if render is not None:
            def photo():
                return render(color=color)

    def build(tree, history):
        return message(tree, catalog(tree), text, history, edits)

    audit_turns(row, role(edits), LIMIT, build, feedback, repeated, host, photo, preflight)
    if host is not None:
        require(record.finish(driver) == row["trace"], "Trajectory or hold drift")


def metrics(rows):
    o = [r["outcome"] for r in rows]
    return dict(n=len(o), strict=sum(t["strict"] for t in o), first=sum(t["first"] for t in o),
                lifted_pair=sum(t["lifted"] == 2 for t in o), stable_pair=sum(t["stable"] == 2 for t in o),
                clear=sum(t["clear"] for t in o), completed_stages=sum(t["stages"] for t in o),
                required_stages=sum(t["required"] for t in o), drops=sum(t["dropped"] for t in o),
                **usage(rows))
