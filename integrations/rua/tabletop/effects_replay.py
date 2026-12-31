"""Replay each planned-transfer condition for one start per language through MCP."""

import asyncio

from . import effects, followup_replay

if __name__ == "__main__":
    asyncio.run(followup_replay.main(effects, "effects"))
