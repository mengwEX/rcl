"""Replay all follow-up choices for one start per language via MCP. No model or new trials."""

import argparse
import asyncio
import hashlib
import tempfile

from ..contact.inference import rgb_digest
from ..contact.mcp_traces import normalize
from ..report import read, require
from ..rsi import fingerprint
from . import followup, tasks, transfers, updates
from .calibration import ROOT


async def replay(row):
    from mcp import Client

    from examples.contact import operate, parameters

    task, seed, method = row["task"], row["seed"], row["guide"]
    transfers.audit(row, task, seed, method, True, shared=True)
    expected = iter(row["turns"])

    def agent(role, user, png):
        t = next(expected, None)
        require(t is not None and fingerprint(role) == t["role_sha256"] and rgb_digest(png) == t["rgb"]
                and hashlib.sha256(user.encode()).hexdigest() == t["user_sha256"], "Different operator input")
        return t["generation"]

    # The client only sees the user's two messages. The phrasing condition is never a tool mode.
    guide = method.removeprefix("contrast_")
    with tempfile.TemporaryDirectory() as temp:
        server = parameters("table-shared", "h1hand", seed, temp, menu=True, references=True, pickup_column=True)
        async with Client(server) as client:
            result = await operate(client, agent, "table-shared", row["instruction"], execute=True,
                                   menu=True, transfer=guide)
    turns = [dict(generation=t["generation"], result=t["result"]) for t in row["turns"]]
    require(next(expected, None) is None and normalize(result["turns"]) == normalize(turns)
            and result["final_scene"] == row["end"]["scene"], "MCP plans, measurements or final observation drift")
    print(seed, task, method, [t["generation"]["raw"] for t in turns], int(row["outcome"]["strict"]), flush=True)
    return len(turns)


async def main(study=followup, stem="followup"):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, choices=study.TEST)
    p.add_argument("--task", choices=updates.TASKS)
    p.add_argument("--method", choices=study.ARMS)
    args = p.parse_args()
    starts = {}
    for seed in study.TEST:
        starts.setdefault(tasks.layout("shared", seed)["zh"], seed)
    seeds = [args.seed] if args.seed is not None else starts.values()
    wanted = {(m, t, s) for m in study.ARMS if not args.method or args.method == m
              for t in updates.TASKS if not args.task or args.task == t for s in seeds}
    n, images = len(wanted), 0
    for entry in read(ROOT/f"{stem}.jsonl.gz"):
        row = entry["row"]
        key = (row["guide"], row["task"], row["seed"])
        if key in wanted:
            images += await replay(row)
            wanted.remove(key)
    require(not wanted, "Missing replay cases")
    print(n, "MCP episodes and", images, "operator images matched")


if __name__ == "__main__":
    asyncio.run(main())
