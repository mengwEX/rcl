"""RUA-side named route plans over the ordinary RCL MCP tools."""

import asyncio

from integrations.rua.contact.evidence import ROOT
from integrations.rua.contact.push import repeated
from integrations.rua.navigation import routes, trials
from integrations.rua.rsi import read_json
from rcl.compact import COMPACT
from rcl.conformance import check_catalog
from rcl.language import RCLError
from rcl.route import prepare


async def preview(call, tree, raw, slots):
    async def check(source):
        return await call("rcl_check", source=source, snapshot=tree["snapshot"], syntax=COMPACT, preview=True)
    if "body.route" not in raw:
        return await check(raw)
    try:
        plan = prepare(raw, tree)
        if len(plan.refs) > slots:
            raise RCLError("BUDGET", "Route exceeds the remaining dispatch slots")
    except RCLError as exc:
        return dict(status="rejected", error=exc.detail)
    item = plan.preview()
    item["checks"] = [await check(source) for source in item["legs"]]
    if any(v["status"] != "valid" for v in item["checks"]):
        item["status"] = "rejected"
    return item


async def operate_route(agent, text, execute, learned, call, observe, log):
    edits = read_json(ROOT/"route-policy.json")["rules"]["selected"] if learned else []
    system = routes.role(True, edits)
    slots, observation = trials.LIMIT, 0
    turns, history = [], []
    tree, png = await observe(observation)
    while slots and tree["scene"]["remaining_ms"] and not repeated(history):
        check_catalog(tree, await call("rcl_catalog"))
        user = routes.message(tree, text, history, slots, True, edits)
        reply = await asyncio.to_thread(agent, system, user, png)
        log("generation", system=system, user=user, generation=reply)
        item = dict(generation=reply)
        raw = reply["raw"]
        if not execute:
            item["check"] = await preview(call, tree, raw, slots)
            turns.append(item)
            break
        flow = routes.dispatch(raw, tree, slots, True, f"rua-{len(turns)}")
        value = stamp = None
        while True:
            try:
                op, args = flow.send(value)
            except StopIteration as end:
                result = end.value
                break
            if op == "observe":
                observation += 1
                tree, png = await observe(observation)
                if tree["snapshot"] != stamp:
                    raise RuntimeError("Unexpected observation after a route leg")
                value = tree
            else:
                value = await call("rcl_"+op, **args)
                if op == "run":
                    if value["before"] != tree["snapshot"]:
                        raise RuntimeError("Receipt does not match the requested state")
                    stamp = value["after"]
        item["result"] = result
        log("route_decision", result=result)
        turns.append(item)
        history.append(routes.feedback(raw, result))
        slots -= max(1, len(result["legs"]))
        if result["status"] == "rejected":
            # A rejected call must leave the current observation unchanged.
            observation += 1
            next_tree, png = await observe(observation)
            if next_tree != tree:
                raise RuntimeError("State changed after rejection")
    return dict(task="maze", instruction=text, execute=execute, turns=turns, final_scene=tree["scene"])
