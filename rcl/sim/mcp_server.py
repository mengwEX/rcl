"""Run an RCL simulation session over MCP stdio. No hardware or TCP endpoints."""

import argparse
from threading import Lock
from typing import Any

from mcp.server import MCPServer

from .backend import ROBOTS, TASKS, supported
from .robot import Humanoid

INSTRUCTIONS = """You control one MuJoCo episode via RCL humanoid/0.2. Observe first.
Use only enabled capabilities with durations on the 20ms grid. Chain calls after
rcl("humanoid/0.2"). Examples: .body.stand(1000ms), .left.hand.move(up,8cm,body,800ms),
.left.hand.index.curl(60%,500ms), .left.hand.reach(goal,2000ms),
.left.hand.reach(40cm,-10cm,1m,world,linear,700ms), or
.left.hand.path(world,via(40cm,0m,1m,500ms),to(50cm,10cm,1m,800ms)).
Parallel calls use .parallel(action,action) with disjoint locks.
Use .wait(1000ms) to let the active local controller continue. Keep batches
within 10000ms and the remaining time. Check for errors before running. Observe
again after a batch. Never replay a relative command with a new ID on timeout.
The RCL motion result and episode.passed are separate. An interrupted command
can coincide with a successful task. End when scene.remaining_ms is zero."""


def server_for(robot):
    server = MCPServer("RCL simulation", instructions=INSTRUCTIONS, log_level="WARNING")
    lock = Lock()

    @server.tool()
    def rcl_observe() -> dict[str, Any]:
        """Read snapshot, body capabilities, scene objects and remaining simulation time."""
        with lock:
            return robot.observe()

    @server.tool()
    def rcl_check(snapshot: str, source: str) -> dict[str, Any]:
        """Preflight one RCL source string without advancing simulation time."""
        with lock:
            return robot.check(snapshot, source)

    @server.tool()
    def rcl_run(request_id: str, snapshot: str, source: str) -> dict[str, Any]:
        """Execute one RCL batch once. Reuse the exact ID, snapshot and source for retries."""
        with lock:
            return robot.run(request_id, snapshot, source)

    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--robot", choices=ROBOTS, default="h1hand")
    parser.add_argument("--task", choices=TASKS, default="reach")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--compensate", action="store_true")
    args = parser.parse_args()
    if not supported(args.robot, args.task):
        parser.error("G1 supports --task stand only")
    with Humanoid(args.task, args.robot, args.seed, compensate=args.compensate) as robot:
        server_for(robot).run(transport="stdio")


if __name__ == "__main__":
    main()
