"""Interactive MCP client. Enter one RCL program per line, or EOF to exit."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters


async def operate(args):
    if args.log:
        args.log.parent.mkdir(parents=True, exist_ok=True)
        args.log.touch(exist_ok=False)
    params = StdioServerParameters(command=sys.executable, args=[
        "-m", "rcl.sim.mcp_server", "--task", args.task, "--robot", args.robot,
        "--seed", str(args.seed), *(["--compensate"] if args.compensate else []),
    ])
    async with Client(params) as client:
        print("MCP", [t.name for t in (await client.list_tools()).tools], flush=True)

        async def call(name, **kwargs):
            response = await client.call_tool(name, kwargs)
            if response.is_error:
                raise RuntimeError(response.content)
            payload = response.structured_content
            if args.log:
                with args.log.open("a", encoding="utf-8") as f:
                    row = {"tool": name, "args": kwargs, "result": payload}
                    if not i and name == "rcl_observe" and args.compensate:
                        row["compensate"] = True
                    f.write(json.dumps(row, allow_nan=False) + "\n")
            return payload

        i = 0
        while True:
            tree = await call("rcl_observe")
            print(json.dumps(tree if i == 0 else tree["scene"], ensure_ascii=False), flush=True)
            if not tree["scene"]["remaining_ms"]:
                break
            line = await asyncio.to_thread(sys.stdin.readline)
            if not line:
                break
            source = line.strip()
            i += 1
            args_ = dict(snapshot=tree["snapshot"], source=source)
            check = await call("rcl_check", **args_)
            print(json.dumps(check), flush=True)
            if check["status"] != "valid":
                continue
            result = await call("rcl_run", request_id=f"manual-{i}", **args_)
            print(json.dumps(result), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", default="push", choices=["push", "stand", "reach"])
    parser.add_argument("--robot", default="h1hand", choices=["h1hand", "h1", "g1"])
    parser.add_argument("--seed", type=int, default=805)
    parser.add_argument("--log", type=Path)
    parser.add_argument("--compensate", action="store_true")
    asyncio.run(operate(parser.parse_args()))
