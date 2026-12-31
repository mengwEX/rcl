"""Run complete programs over MCP, one per line or a single UTF-8 file."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters

from rcl.compact import COMPACT


async def operate(args):
    program = args.program.read_bytes().decode("utf-8") if args.program else None
    if args.log:
        args.log.parent.mkdir(parents=True, exist_ok=True)
        args.log.touch(exist_ok=False)
    params = StdioServerParameters(command=sys.executable, args=[
        "-m", "rcl.sim.mcp_server", "--task", args.task, "--robot", args.robot,
        "--seed", str(args.seed), *(["--compensate"] if args.compensate else []),
        *(["--fingertips"] if args.fingertips else []),
        *(["--finger-names"] if getattr(args, "finger_names", False) else []),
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
                    if not i and name == "rcl_observe" and args.fingertips:
                        row["fingertips"] = True
                        if getattr(args, "finger_names", False):
                            row["finger_names"] = True
                    f.write(json.dumps(row, allow_nan=False) + "\n")
            return payload

        i = 0
        while True:
            tree = await call("rcl_observe")
            print(json.dumps(tree if i == 0 else tree["scene"], ensure_ascii=False), flush=True)
            if not tree["scene"]["remaining_ms"] or (program is not None and i):
                break
            if args.syntax == COMPACT:
                menu = await call("rcl_catalog")
                if (menu["snapshot"], menu["profile"]) != (tree["snapshot"], tree["profile"]):
                    raise RuntimeError("Catalog and observation have different snapshots or profiles")
                print(json.dumps(menu), flush=True)
            if program is None:
                line = await asyncio.to_thread(sys.stdin.readline)
                if not line:
                    break
                source = line.rstrip("\r\n")
            else:
                source = program
            i += 1
            args_ = dict(snapshot=tree["snapshot"], source=source, syntax=args.syntax)
            check = await call("rcl_check", **args_, preview=args.preview)
            print(json.dumps(check), flush=True)
            if check["status"] != "valid":
                if program is not None:
                    return 2
                continue
            result = await call("rcl_run", request_id=f"manual-{i}", **args_)
            print(json.dumps(result), flush=True)
        if program is not None and i:
            return {"rejected": 2, "failed": 3, "interrupted": 4}.get(result["status"], 0)
        return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", default="push", choices=["push", "stand", "reach"])
    parser.add_argument("--robot", default="h1hand", choices=["h1hand", "h1", "g1"])
    parser.add_argument("--seed", type=int, default=805)
    parser.add_argument("--log", type=Path)
    parser.add_argument("--program", type=Path, help="Submit this file as one batch, then exit")
    parser.add_argument("--syntax", choices=("rcl", COMPACT), default="rcl")
    parser.add_argument("--preview", action="store_true", help="Include planned effects in check before executing")
    parser.add_argument("--compensate", action="store_true")
    parser.add_argument("--fingertips", action="store_true")
    parser.add_argument("--finger-names", action="store_true")
    sys.exit(asyncio.run(operate(parser.parse_args())))
