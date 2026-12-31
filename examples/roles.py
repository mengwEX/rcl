"""Use three in-process MCP connections to the same simulated robot."""

import argparse
import asyncio
import json
from contextlib import AsyncExitStack, nullcontext

from mcp import Client

from examples.arm import BenchArm
from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.conformance import check_catalog, check_durations
from rcl.mcp_server import role_servers
from rcl.receipt import verify_success


async def call(client, tool, **arguments):
    result = await client.call_tool(tool, arguments)
    if result.is_error:
        raise RuntimeError(result.content)
    return result.structured_content


async def trial(model):
    if model == "h1hand":
        from rcl.sim import Humanoid
        session = Humanoid("stand", "h1hand", 63680, fingertips=True)
        actions = ["body.stand(2000ms)", "left.hand.index.move_mm(up,8,1200ms)"]
    else:
        session = nullcontext(Adapter(BenchArm(model)))
        actions = ["tool.move_mm(up,30,1200ms)"]
    # One owner selects roles, robot and lock. No client can change its role.
    with session as robot:
        async with AsyncExitStack() as stack:
            clients = {}
            tools = {}
            for role, host in role_servers(robot).items():
                client = await stack.enter_async_context(Client(host))
                clients[role] = client
                tools[role] = len((await client.list_tools()).tools)
            observer, planner, executor = (clients[role] for role in ("observe", "plan", "control"))
            before = await call(observer, "rcl_observe")
            verified, blocked = [], 0
            for i, source in enumerate(actions):
                check_catalog(before, await call(observer, "rcl_catalog"))
                check_durations(before, await call(observer, "rcl_durations", window_ms=80), window_ms=80)
                plan = dict(snapshot=before["snapshot"], syntax=COMPACT, source=source)
                checked = await call(planner, "rcl_check", **plan, preview=True)
                if checked["status"] != "valid":
                    raise RuntimeError(checked)
                order = dict(request_id=f"step-{i}", **plan)
                for reader in (observer, planner):
                    if not (await reader.call_tool("rcl_run", order)).is_error:
                        raise RuntimeError("A restricted connection accepted the dispatch tool")
                    blocked += 1
                if await call(observer, "rcl_observe") != before:
                    raise RuntimeError("The robot changed during planning")
                receipt = await call(executor, "rcl_run", **order)
                after = await call(observer, "rcl_observe")
                proof = verify_success(before, source, receipt, after, request_id=order["request_id"], syntax=COMPACT)
                if await call(executor, "rcl_run", **order) != receipt:
                    raise RuntimeError("A retry returned another receipt")
                old = await call(planner, "rcl_check", **plan)
                if old.get("error", {}).get("code") != "STALE" or await call(observer, "rcl_observe") != after:
                    raise RuntimeError("Expected a stale plan and no further motion")
                verified.append(dict(source=source, elapsed_ms=proof["elapsed_ms"], reports=proof["reports"]))
                before = after
            return dict(model=model, tools=tools, blocked=blocked, verified=verified)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=("counts", "mm", "h1hand"), default="counts")
    print(json.dumps(asyncio.run(trial(parser.parse_args().model)), indent=2))
