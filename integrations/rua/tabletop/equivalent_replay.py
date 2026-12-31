"""Replay all alternate spellings and one full start per language via MCP, without inference."""

import asyncio

from ..report import read, require
from . import equivalent, tasks
from .calibration import ROOT
from .followup_replay import replay


async def main():
    starts = {}
    for seed in equivalent.TEST:
        starts.setdefault(tasks.layout("shared", seed)["zh"], seed)
    expected = {(s, t, m) for s in starts.values() for t in tasks.TASKS for m in equivalent.ARMS}
    episodes = images = matches = 0
    for entry in read(ROOT/"equivalent.jsonl.gz"):
        row = entry["row"]
        key = row["seed"], row["task"], row["guide"]
        changed = bool(equivalent.matches(row))
        if key in expected or changed:
            images += await replay(row)
            episodes += 1
            matches += int(changed)
            expected.discard(key)
    require(not expected, "Missing replay cases")
    print(episodes, "MCP episodes and", images, "operator images matched,", matches, "used an alternate name")


if __name__ == "__main__":
    asyncio.run(main())
