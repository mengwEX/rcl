"""Bind any single-writer RCL host to MCP stdio."""

from threading import Lock
from typing import Any

from mcp.server import MCPServer


def server_for(robot, *, name="RCL", instructions=None):
    server = MCPServer(name, instructions=instructions, log_level="WARNING")
    lock = Lock()

    @server.tool()
    def rcl_observe() -> dict[str, Any]:
        """Read snapshot, body capabilities, scene objects and current time budget."""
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
