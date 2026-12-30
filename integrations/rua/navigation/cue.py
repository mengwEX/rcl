"""A cue vanishes before the destination lamps light up. The model must connect two observations."""

import json
import re
from random import Random

from rcl import memory, visit
from rcl.compact import catalog
from rcl.language import MAX_MS, RCLError, check_source

from ..report import require
from . import junction, routes

HISTORY = ("current", "recent", "journal", "remember", "masked")
DELAYED = ("attend", "lit", "tagged", "blind_id", "blind_tag")
METHODS = HISTORY+DELAYED
HIDDEN = ("masked", "blind_id", "blind_tag")
GO = re.compile(r"body\.go\([a-z][a-z0-9_]*\)")
SYSTEM = """You operate a simulated humanoid. Follow the user's instruction with one RCL call per reply.
Return only one complete call. body.go(id) walks to a single listed landmark in 6000 ms.
Use its bare lowercase letter. Check the current view after every call.
Use any earlier measurements as history only. Tags describe lamps. A lamp can go dark or change color.
Stay until time expires after the final arrival."""
NOTE = """To save the visible tags of a landmark before leaving, reply with remember(id) by itself.
Use its bare ID. This takes one call without moving. Saved measurements will appear in later views."""
ATTEND = """Read earlier_measurements in order, oldest first. The old ID is where the tag was measured.
For a request about a past color, find that color in the history and then read current_lamps.
Move to the ID showing that color now. Return a single body.go(id) with the current lowercase ID."""
CHOOSE = """You operate a humanoid. Copy ONE command from the current options. Nothing else.
Past observations are in time order. A past ID identifies the source of a reading.
Use the requested historical color to choose among the lamps visible now."""


def options(method, tree, slots):
    """A tag is actionable only if it is currently unique. Do not consult any historical reading here."""
    if method not in ("lit", "blind_id", "tagged", "blind_tag") or not tree["scene"]["tick"]:
        return []
    tokens = visit.options(tree, slots=slots)["tokens"]
    rows = []
    for point in memory.scan(tree).public()["points"]:
        if point["role"] != "target":
            continue
        for tag in point["tags"]:
            if "@"+tag not in tokens:
                continue
            name = point["id"]
            command = f"body.go({name})" if method in ("lit", "blind_id") else f"body.visit(@{tag})"
            rows.append(dict(id=name, color=tag, command=command))
    return rows


def lights(seed, variant, tick, *, hidden=False):
    """All continuations share the same physical map, IDs, instruction and final lights."""
    ids = junction.signs(seed)[0]
    colors = Random(40*seed+7).sample(["red", "blue", "green"], 3)
    values = dict.fromkeys(ids, "off")
    if tick == 0 and not hidden:
        values[ids[0]] = colors[junction.exit_index(seed, variant)-2]
    if tick >= junction.CHANGE:
        values.update(zip(ids[2:], colors))
    return values


def request(seed):
    a, b = junction.signs(seed)[0][:2]
    if seed % 2:
        return (f"记住出发时 {a} 的灯色。先走到 {a}，再走到 {b}，每段 6 秒。"
                "出发后提示灯就会熄灭。到岔路后，走到与最初提示灯同色的出口，"
                "不要碰墙，在终点留到计时结束。")
    return (f"Remember the initial lamp color at {a}. First walk to {a}, then to {b}, 6 s per leg. "
            "The first lamp goes out after departure. At the junction, go to the exit matching the initial color. "
            "Avoid walls and stay at the exit until time expires.")


def prompt(method, tree, text, history, slots):
    s = tree["scene"]
    remaining = s["remaining_ms"]
    ms = catalog(tree)["calls"]["body.go"]["ms"]
    wait = f"wait_ms({min(remaining, MAX_MS)})"
    if remaining < ms:
        return routes.IDLE, json.dumps(dict(remaining_ms=remaining, slots_left=slots, available_calls=[wait]),
                                       separators=(",", ":"))
    records = [h["reading"] for h in history if h["reading"] is not None]
    window = {"current": 0, "recent": 1}.get(method, memory.MAX_SCANS)
    earlier = [dict(age_ms=r["age_ms"], points=r["points"]) for r in memory.recall(records, tree, window=window)]
    current = memory.scan(tree).public()["points"]
    moves = [h["action"] for h in history]
    choices = options(method, tree, slots)
    if choices:
        past = [dict(age_ms=r["age_ms"], id=p["id"], color=tag)
                for r in earlier if r["age_ms"] > 0 for p in r["points"] for tag in p["tags"]]
        data = dict(instruction=text, remaining_ms=remaining, slots_left=slots, attempts=moves,
                    past=past, options=[*choices, dict(command=wait)])
        return CHOOSE, json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    data = dict(instruction=text, remaining_ms=remaining, slots_left=slots, ids=sorted(s["objects"]),
                current_lamps=current, earlier_measurements=earlier, attempts=moves, wait=wait)
    system = SYSTEM+("\n"+NOTE if method == "remember" else "")
    if method == "attend" and s["tick"] and current:
        system += "\n"+ATTEND
    return system, json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def flow(method, raw, tree, slots, i):
    try:
        check_source(raw)
        if method == "remember" and "remember" in raw:
            note = memory.scan(tree, source=raw)
            return dict(status="remembered", note=note.public(), preview=None, legs=[])
        wait = f'wait_ms({min(tree["scene"]["remaining_ms"], MAX_MS)})'
        choices = options(method, tree, slots)
        if choices and raw.strip() != wait:
            if raw.strip() not in [row["command"] for row in choices]:
                raise RCLError("SYNTAX", "Expected one current lamp command or the offered wait")
            if method in ("tagged", "blind_tag"):
                return (yield from visit.dispatch(raw, tree, slots, f"rua-{i}"))
        if not GO.fullmatch(raw.strip()) and raw.strip() != wait:
            raise RCLError("SYNTAX", "Expected a single travel leg or the offered wait")
    except RCLError as exc:
        return dict(status="rejected", error=exc.detail, preview=None, legs=[])
    result = yield from routes.dispatch(raw, tree, slots, False, f"rua-{i}")
    for leg in result["legs"]:
        if "receipt" in leg:
            require(leg["receipt"]["request_id"] == f"rua-{i}-1", "Unexpected travel receipt ID")
    return result


def feedback(method, tree, raw, result):
    action = routes.feedback(raw, result)
    reading = None
    if method == "remember":
        if result["status"] == "remembered":
            reading = memory.scan(tree, source=raw)
    elif method != "current":
        reading = memory.scan(tree)
    return dict(action=action, status=result["status"], reading=reading)
