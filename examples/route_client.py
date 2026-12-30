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


async def preview(call, tree, raw, slots, *, allow_hold=False, junction=False):
    async def check(source):
        return await call("rcl_check", source=source, snapshot=tree["snapshot"], syntax=COMPACT, preview=True)
    if junction and "body.visit" in raw:
        from rcl.visit import prepare as prepare_visit
        try:
            plan = prepare_visit(raw, tree, slots=slots)
        except RCLError as exc:
            return dict(status="rejected", error=exc.detail)
        item = plan.preview()
        item["first_check"] = await check(plan.current(tree)[0])
        if item["first_check"]["status"] != "valid":
            item["status"] = "rejected"
        return item
    if "body.route" not in raw:
        return await check(raw)
    try:
        plan = prepare(raw, tree, allow_hold=allow_hold)
        if len(plan.preview()["legs"]) > slots:
            raise RCLError("BUDGET", "Route exceeds the remaining dispatch slots")
    except RCLError as exc:
        return dict(status="rejected", error=exc.detail)
    item = plan.preview()
    item["checks"] = [await check(source) for source in item["legs"]]
    if any(v["status"] != "valid" for v in item["checks"]):
        item["status"] = "rejected"
    return item


async def run_steps(flow, call, observe, observation, tree, png):
    """Advance a client plan over MCP without skipping a new measurement."""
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
                raise RuntimeError("Unexpected observation after a plan step")
            value = tree
        else:
            value = await call("rcl_"+op, **args)
            if op == "run":
                if value["before"] != tree["snapshot"]:
                    raise RuntimeError("Receipt does not match the requested state")
                stamp = value["after"]
    return result, observation, tree, png


async def operate_route(agent, text, execute, learned, call, observe, log, *, hold=False, guide=None,
                        junction=False, sign_guide=None, memory=None):
    if junction:
        from integrations.rua.navigation import cue, junction_trials
        if learned or hold or guide:
            raise ValueError("Junction has its own guide")
        if memory and (sign_guide or memory not in cue.METHODS or memory in cue.HIDDEN):
            raise ValueError("Unknown or conflicting cue guide")
        method, advice = memory or sign_guide or "visit", ""
        if method in junction_trials.ADVISED:
            from integrations.rua.navigation.selector_study import note
            advice = read_json(ROOT/"selectors-policy.json")["review"]["advice"]
            if not advice or note(advice) != advice:
                raise ValueError("No accepted documentation sentence")
    edits = read_json(ROOT/"route-policy.json")["rules"]["selected"] if learned else []
    if hold:
        edits = ["exact", "deadline"]
    if guide:
        from integrations.rua.navigation.deadline import UPDATES
        edits = UPDATES[guide]
        hold = "deadline" in edits
    slots, observation = trials.LIMIT, 0
    turns, history = [], []
    tree, png = await observe(observation)
    while slots and tree["scene"]["remaining_ms"] and not repeated(history):
        check_catalog(tree, await call("rcl_catalog"))
        if junction:
            system, user = junction_trials.prompt(method, tree, text, history, slots, advice=advice)
        else:
            system = routes.current_role(tree, True, edits)
            user = routes.message(tree, text, history, slots, True, edits)
        reply = await asyncio.to_thread(agent, system, user, png)
        log("generation", system=system, user=user, generation=reply)
        item = dict(generation=reply)
        raw = reply["raw"]
        if not execute:
            if memory:
                from .transfer_client import preview as preview_flow
                check = await preview_flow(cue.flow(memory, raw, tree, slots, len(turns)), call)
                item["check"] = dict(check, status="previewed") if check["status"] == "remembered" else check
            else:
                item["check"] = await preview(call, tree, raw, slots, allow_hold=hold, junction=junction)
            turns.append(item)
            break
        if junction:
            flow = junction_trials.flow(method, raw, tree, slots, len(turns))
        else:
            flow = routes.dispatch(raw, tree, slots, True, f"rua-{len(turns)}", allow_hold=hold)
        before = tree
        result, observation, tree, png = await run_steps(flow, call, observe, observation, tree, png)
        item["result"] = result
        log("route_decision", result=result)
        turns.append(item)
        history.append(cue.feedback(memory, before, raw, result) if memory else routes.feedback(raw, result))
        slots -= max(1, len(result["legs"]))
        if result["status"] == "rejected":
            # A rejected call must leave the current observation unchanged.
            observation += 1
            next_tree, png = await observe(observation)
            if next_tree != tree:
                raise RuntimeError("State changed after rejection")
    return dict(task="cue" if memory else "junction" if junction else "maze", instruction=text, execute=execute,
                turns=turns, final_scene=tree["scene"])
