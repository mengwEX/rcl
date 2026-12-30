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
    def rcl_catalog() -> dict[str, Any]:
        """List compact/0.4 signatures, frames, locks and default times for this snapshot."""
        with lock:
            return robot.catalog()

    @server.tool()
    def rcl_check(snapshot: str, source: str, syntax: str = "rcl", preview: bool = False) -> dict[str, Any]:
        """Check rcl or compact/0.4. preview=true adds planned effects or an available rejection diagnostic."""
        with lock:
            return robot.check(snapshot, source, syntax=syntax, preview=preview)

    @server.tool()
    def rcl_compare(snapshot: str, source: str, reference: str, syntax: str = "rcl",
                    reference_syntax: str | None = None) -> dict[str, Any]:
        """Preflight both plans and compare their actions without dispatch. Agreement cannot verify intent."""
        with lock:
            return robot.compare(snapshot, source, reference, syntax=syntax, reference_syntax=reference_syntax)

    @server.tool()
    def rcl_run(request_id: str, snapshot: str, source: str, syntax: str = "rcl") -> dict[str, Any]:
        """Run rcl or compact/0.4 once. Retry only with the same ID, snapshot, syntax and source."""
        with lock:
            return robot.run(request_id, snapshot, source, syntax=syntax)

    return server
