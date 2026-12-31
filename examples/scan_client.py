"""MCP client for a fixed rule over fresh switch readings. Only the simulator knows the next panel."""

import asyncio
import hashlib

from integrations.rua.report import require
from integrations.rua.rsi import fingerprint
from integrations.rua.switch import guides, paced, signals
from rcl.compact import COMPACT
from rcl.conformance import check_catalog, check_tree
from rcl.language import RCLError, check_source


async def operate_scan(agent, text, execute, call, observe, log, method):
    tree = await call("rcl_observe")
    check_tree(tree)
    capability = next(n for n in tree["nodes"] if n["path"] == "left.hand")["actions"]["press"]
    schedule = signals.EARLIER if method in paced.EARLY else signals.APPROACH
    require(capability["approach_ms"] == schedule, "Schedule does not match the switch")
    seen = {tree["snapshot"]}
    turns, history, frame = [], [], 0

    async def sample():
        nonlocal frame
        current, png = await observe(frame)
        frame += 1
        require(current == tree, "Scene changed before the image was registered")
        check_catalog(tree, await call("rcl_catalog"))
        measurement = guides.sample(png)
        log("scan", snapshot=tree["snapshot"], sample=measurement)
        return measurement, png

    async def dispatch(source, name):
        nonlocal tree
        batch = dict(snapshot=tree["snapshot"], source=source, syntax=COMPACT)
        check = await call("rcl_check", **batch, preview=True)
        item = dict(source=source, check=check)
        if not execute or check["status"] != "valid":
            return item
        result = await call("rcl_run", **batch, request_id=name)
        observed = await call("rcl_observe")
        check_tree(observed)
        current, next_scene = tree["scene"], observed["scene"]
        elapsed = (next_scene["tick"]-current["tick"])*current["tick_ms"]
        require(result["request_id"] == name and result["before"] == tree["snapshot"] and
                result["after"] == observed["snapshot"] and observed["snapshot"] not in seen and
                0 < elapsed == result["elapsed_ms"] <= check["planned_ms"] and
                next_scene["remaining_ms"] == current["remaining_ms"]-elapsed and
                (result["status"] != "succeeded" or elapsed == check["planned_ms"]),
                "Unexpected receipt, snapshot or elapsed time")
        seen.add(observed["snapshot"])
        tree = observed
        return dict(item, receipt=result, after=tree)

    for i in range(3):
        # A preview must not advance the clock. Under execution the stand controller runs during this charge.
        cost = None
        if execute:
            cost = await dispatch(f"wait_ms({paced.COST})", f"clock-{i}")
            require(cost.get("receipt", {}).get("status") == "succeeded", "Posture hold failed")
        first, png = await sample()
        role, user = paced.prompt(tree, text, history, first, method)
        gen = await asyncio.to_thread(agent, role, user, png)
        log("generation", system=role, user=user, generation=gen)
        raw = gen["raw"]
        legs, samples = [], [first]
        result = dict(status="succeeded", legs=legs)
        turns.append(dict(tree=tree, cost=cost, samples=samples, light_sample=first, rgb=first["rgb"],
                          user_sha256=hashlib.sha256(user.encode()).hexdigest(), role=fingerprint(role),
                          generation=gen, result=result))
        try:
            check_source(raw)
            plan = None
            if user == "wait_remaining()":
                if raw.strip() != user:
                    raise RCLError("NO_CHOICE", "Use the offered timer call")
            else:
                form, choices = paced.menu(tree, method)
                if raw.strip() not in choices:
                    raise RCLError("NO_CHOICE", "Copy one offered scan rule")
                plan = form.prepare(raw, tree)
            while True:
                if legs:
                    measured, _ = await sample()
                    samples.append(measured)
                before = tree
                source = user
                if plan:
                    reading = paced.reading(tree, samples[-1])
                    source = plan.bind(tree, reading)
                key = f"agent-{i}-{len(legs)}"
                leg = await dispatch(source, key)
                legs.append(leg)
                if "receipt" not in leg:
                    check = leg["check"]
                    if check["status"] != "valid":
                        result.update(status="failed" if len(legs) > 1 else "rejected", error=check["error"])
                    else:
                        result["status"] = "previewed"
                    break
                receipt = leg["receipt"]
                if not plan:
                    result["status"] = receipt["status"]
                    break
                plan = plan.advance(before, reading, key, receipt, tree)
                if not plan.remaining:
                    break
        except RCLError as exc:
            result.update(status="failed" if legs else "rejected", error=exc.detail)
        if result["status"] != "succeeded" or not tree["scene"]["remaining_ms"]:
            break
        history.append(dict(wrote=raw, measured_ms=[v["actual"] for leg in legs for v in leg["receipt"]["reports"]]))
    return dict(task="switch", instruction=text, execute=execute, turns=turns, final_scene=tree["scene"])
