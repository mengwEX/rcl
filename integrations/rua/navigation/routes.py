"""Plan named routes in the RUA client. Check and run ordinary compact batches on the device."""

import hashlib
import json

from rcl.compact import COMPACT, catalog
from rcl.conformance import check_tree
from rcl.language import MAX_MS, RCLError
from rcl.route import MAX_LEGS, prepare

from ..contact.inference import checkpoint, rgb_digest
from ..contact.push import repeated
from ..operator import mm
from ..report import require
from ..rsi import fingerprint
from . import trials

ROLE = """Control a simulated humanoid. Write one offered call, no prose or formatting.
Read the letter in each colored circle on the camera image. Follow the requested colors in order.
A go call finishes its own travel. Use bare lowercase IDs. Wait only after all requested visits.
Every observed arrival is listed below. Each batch returns a fresh observation."""
ROUTE = """A route lists the letters for multiple visits in order. Write just one body.route call for them.
Each leg is checked and measured separately. After the last arrival, send the remaining hold in a new turn."""
HOLD = """For a route followed by a hold until episode end, write one body.route_hold call.
Pass the letters in visit order as positional arguments separated by commas.
Each leg is checked separately before starting the next one. The last step waits until the clock runs out.
For a route without a hold, write one body.route call instead."""
FOCUS = """Control a simulated humanoid using one complete RCL call. No other text.
Read the lowercase letter in each colored circle on the camera image.
Use body.route_hold to visit the requested colors in order and stay at the end until time expires.
Pass the letters in visit order, separated by commas, with no quotes. Each leg is checked separately.
Return exactly one line ending with the closing parenthesis."""
IDLE = """Control a simulated humanoid using RCL. No further movement fits the available time.
Copy the offered wait_ms call exactly, with its number and parentheses. No explanation."""
HINTS = {
    "exact": "Write exactly one line, ending with the closing parenthesis. Never append a wait to a movement.",
    "legend": "Identify the letter inside each requested color, then write those letters in the requested order.",
    "remaining": "When no further whole leg fits, use the offered hold to finish the episode.",
    "ordered": "The IDs in a route are positional arguments separated by commas. Choose the order from the image.",
    "terminal": "If there is only one available call, output that call exactly once.",
}


def role(routes, edits):
    if "focus" in edits:
        return FOCUS
    spec = HOLD if "deadline" in edits else ROUTE
    return "\n".join([ROLE]+([spec] if routes else [])+[HINTS[k] for k in edits if k in HINTS])


def current_role(tree, routes, edits):
    if "refresh" in edits and tree["scene"]["remaining_ms"] < catalog(tree)["calls"]["body.go"]["ms"]:
        return IDLE
    return role(routes, edits)


def message(tree, text, history, slots, routes, edits):
    s = tree["scene"]
    call = catalog(tree)["calls"]["body.go"]
    leg = call["ms"]
    capacity = min(slots, MAX_LEGS, s["remaining_ms"]//leg)
    choices = {}
    if routes and "deadline" in edits:
        counts = [n for n in range(2, min(capacity, slots-1)+1) if 0 < s["remaining_ms"]-n*leg <= MAX_MS]
        if counts:
            choices["body.route_hold(id1,id2,...)"] = dict(effect="walk the listed route and stay until episode end",
                                                            min_ids=min(counts), max_ids=max(counts), ms_per_id=leg,
                                                            hold_ms="remaining_ms minus travel time", extra_slots=1)
    if capacity >= 2 and routes and "focus" not in edits:
        choices["body.route(id1,id2,...)"] = dict(effect="walk the listed route", min_ids=2,
                                                   max_ids=capacity, ms_per_id=leg)
    if capacity:
        choices[call["signature"]] = dict(effect="walk to a single marker", ms=leg)
    choices[f'wait_ms({min(10000,s["remaining_ms"])})'] = dict(effect="stay at the current target")
    if not capacity and ("terminal" in edits or "refresh" in edits):
        return json.dumps(dict(remaining_ms=s["remaining_ms"], slots_left=slots, available_calls=choices),
                          separators=(",", ":"))
    data = dict(instruction=text, ids=sorted(s["objects"]), body_mm=mm(s["body_origin_m"]),
                remaining_ms=s["remaining_ms"], slots_left=slots, available_calls=choices,
                arrived_at=[k for h in history for k in h["arrivals"]], previous=history[-2:])
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def dispatch(raw, start, slots, routes, request, *, allow_hold=False):
    """Pure client protocol. A connection error must propagate, never advance a plan on a timeout."""
    tree, plan, preview = start, None, None
    legs, receipts = [], []
    if routes and "body.route" in raw:
        try:
            plan = prepare(raw, tree, allow_hold=allow_hold)
            if len(plan.preview()["legs"]) > slots:
                raise RCLError("BUDGET", "Route exceeds the remaining dispatch slots")
            preview = plan.preview()
        except RCLError as exc:
            return dict(status="rejected", error=exc.detail, legs=[])

    while True:
        try:
            source = raw if plan is None else plan.next_call(tree, receipts)
        except RCLError as exc:
            return dict(status="failed", error=exc.detail, preview=preview, legs=legs)
        if source is None:
            return dict(status="succeeded", preview=preview, legs=legs)
        args = dict(source=source, snapshot=tree["snapshot"], syntax=COMPACT)
        check = yield "check", dict(args, preview=True)
        item = dict(source=source, check=check)
        legs.append(item)
        if check["status"] != "valid":
            return dict(status="rejected", error=check["error"], preview=preview, legs=legs)
        receipt = yield "run", dict(args, request_id=f"{request}-{len(legs)}")
        item["receipt"] = receipt
        tree = yield "observe", {}
        item["after"] = tree
        receipts.append(receipt)
        if plan is None or receipt["status"] != "succeeded":
            return dict(status=receipt["status"], error=receipt.get("error"), preview=preview, legs=legs)


def execute(generator, call):
    value = None
    while True:
        try:
            name, args = generator.send(value)
        except StopIteration as done:
            return done.value
        value = call(name, args)


def feedback(raw, result):
    arrived = []
    for leg in result["legs"]:
        for r in leg.get("receipt", {}).get("reports", []):
            a = r["action"]
            if a["op"] == "go" and "ref" in a and r["status"] == "succeeded":
                arrived.append(a["ref"])
    return dict(program=raw, status=result["status"], arrivals=arrived,
                error=(result.get("error") or {}).get("code"))


def episode(env, robot, seed, params, agent, routes, edits=(), *, color=True, images=None):
    from rcl.adapter import Adapter

    from .camera import overhead
    from .maze import Driver, Recorder
    labels, palette, text = trials.registration(seed)
    system = role(routes, edits)
    record = Recorder(env, robot, seed)
    driver = Driver(record.u, robot, labels, record.apply, params)
    host = Adapter(driver)
    history, turns, slots = [], [], trials.LIMIT
    with overhead(record.u) as camera:
        while slots and not repeated(history):
            tree = host.observe()
            check_tree(tree)
            if not tree["scene"]["remaining_ms"]:
                break
            png = camera(driver.points, palette, color=color)
            rgb = rgb_digest(png)
            if images and not (images/(rgb+".png")).exists():
                (images/(rgb+".png")).write_bytes(png)
            user = message(tree, text, history, slots, routes, edits)
            active = current_role(tree, routes, edits)
            generation = agent(active, user, png)
            raw = generation["raw"]
            result = execute(dispatch(raw, tree, slots, routes, f"rua-{len(turns)}", allow_hold="deadline" in edits),
                             lambda name, args: getattr(host, name)(**args))
            require(host.last_fault is None, "Driver fault")
            history.append(feedback(raw, result))
            turns.append(dict(tree=tree, generation=generation, result=result, rgb=rgb,
                              user_sha256=hashlib.sha256(user.encode()).hexdigest()))
            if "refresh" in edits:
                turns[-1]["role_sha256"] = fingerprint(active)
            slots -= max(1, len(result["legs"]))
    return dict(seed=seed, robot=robot, routes=routes, color=color, edits=list(edits), instruction=text,
                operator=checkpoint(), system=fingerprint(system), turns=turns,
                end=host.observe(), outcome=record.outcome())
