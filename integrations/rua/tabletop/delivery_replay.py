"""Check both languages and every display condition on the real MCP client and simulator."""

import asyncio

from . import delivery, followup_replay

if __name__ == "__main__":
    asyncio.run(followup_replay.main(delivery, "delivery"))
