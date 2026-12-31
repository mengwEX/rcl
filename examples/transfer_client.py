"""RUA-selected object transfers over the existing observe, check and run tools."""

import asyncio

from integrations.rua import reconsider
from integrations.rua.contact.push import repeated
from integrations.rua.tabletop import (
    bindings,
    lessons,
    menus,
    patterns,
    prefixes,
    spelling,
    transfers,
    trials,
    updates,
)
from rcl import RCLError, expect, macro, references, routine, script
from rcl.conformance import check_catalog

from .route_client import run_steps


async def preview(flow, call):
    """Preflight only the immediately available stage of a static plan."""
    try:
        name, args = next(flow)
    except StopIteration as end:
        return end.value
    if name != "check":
        raise RuntimeError("Expected a preflight before motion")
    return await call("rcl_check", **args)


async def operate_transfer(agent, task, text, execute, call, observe, log, method, *, after_pickups=None):
    from rcl.transfer import prepare
    slots, index = trials.LIMIT, 0
    turns, history, prior = [], [], []
    guide, options, extra = transfers, {}, {}
    if after_pickups is not None:
        if method not in updates.ALL:
            raise ValueError("Only a continuation can carry a second pickup order")
        expect.pickup_tokens(after_pickups, "tool")
        guide, options = updates, dict(after_pickups=after_pickups)
        extra.update(options)
    tree, png = await observe(index)
    while slots and tree["scene"]["remaining_ms"] and not repeated(history) and not updates.done(method, prior):
        check_catalog(tree, await call("rcl_catalog"))
        try:
            role, user = guide.prompt(tree, text, history, slots, method, prior, **options)
        except RCLError as exc:
            if after_pickups is None or not updates.released(prior):
                raise
            extra["continuation_error"] = exc.detail
            log("continuation_error", error=exc.detail)
            break
        reply = await asyncio.to_thread(agent, role, user, png)
        log("generation", system=role, user=user, generation=reply)
        raw = reply["raw"]
        flow = guide.flow(raw, tree, slots, method, len(turns), prior, **options)
        item = dict(generation=reply)
        if not execute:
            item["check"] = await preview(flow, call)
            if item["check"]["status"] == "valid":
                source = raw
                if method in menus.METHODS:
                    menu = menus.menu(tree, slots, method)
                    number, source = menu.bind(raw, tree, slots=slots, literal=method == "literal")
                    item.update(selected=number, bound=source)
                elif method in bindings.METHODS:
                    menu = bindings.options(tree, slots, method)
                    number, program = menu.bind(raw, tree, slots=slots)
                    source = menu.expansions[number-1]
                    item.update(selected=number, program=program, bound=source)
                elif method in spelling.METHODS+reconsider.ALL:
                    source = item["bound"] = macro.bind(raw, tree, library=patterns.library("named"),
                                                        tags=method in spelling.ALIASED+reconsider.ALL)
                elif method in prefixes.METHODS:
                    library, _, menu = prefixes.options(tree, slots, method)
                    if menu:
                        number, program = menu.bind(raw, tree, slots=slots, library=library)
                        item.update(selected=number, program=program)
                        source = item["bound"] = menu.expansions[number-1]
                    else:
                        source = item["bound"] = macro.bind(raw, tree, library=library, tags=True)
                elif method in patterns.CALLS:
                    source = item["bound"] = patterns.bind(raw, tree, method)
                elif method in lessons.ORDERS:
                    source = item["bound"] = routine.bind(raw, tree, allowed=lessons.allowed())
                elif method in transfers.REGISTERED:
                    source = item["bound"] = references.bind(raw, tree, tags=method in ("aliases", *updates.ALL))
                if method in transfers.SCRIPTS+transfers.REGISTERED+transfers.GUARDED and (
                        "\n" in source.strip() or source.strip() == script.REST):
                    item["plan"] = script.prepare(source, tree, slots=slots).preview()
                elif ".transfer" in source:
                    item["plan"] = prepare(source, tree, slots=slots, max_pairs=transfers.limit(method)).preview()
            turns.append(item)
            break
        before = tree
        result, index, tree, png = await run_steps(flow, call, observe, index, tree, png)
        prior.append(dict(tree=before, result=result))
        item["result"] = result
        log("transfer_decision", result=result)
        turns.append(item)
        history.append(transfers.feedback(raw, result))
        slots -= max(1, len(result["legs"]))
        if result["status"] == "rejected":
            index += 1
            latest, png = await observe(index)
            if latest != tree:
                raise RuntimeError("State changed after rejection")
    return dict(task=task, instruction=text, execute=execute, turns=turns, final_scene=tree["scene"], **extra)
