"""Bind any single-writer RCL host to MCP stdio."""

from threading import Lock
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ResourceNotFoundError
from pydantic import Field

from .language import MAX_MS

Window = Annotated[int, Field(strict=True, ge=1, le=MAX_MS)]


def server_for(robot, *, name="RCL", instructions=None, camera=None):
    server = MCPServer(name, instructions=instructions, log_level="WARNING")
    lock = Lock()

    if camera is not None:
        @server.resource("rcl://camera/{snapshot}", name="Snapshot camera", mime_type="image/png")
        def image(snapshot: str) -> bytes:
            """Read a PNG from the current observation without advancing time."""
            with lock:
                if robot.observe()["snapshot"] != snapshot:
                    raise ResourceNotFoundError("STALE: observe before requesting a camera frame")
                png = camera()
                if robot.observe()["snapshot"] != snapshot:
                    raise ResourceNotFoundError("STALE: the observation changed during capture")
                return png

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
    def rcl_durations(window_ms: Window | None = None) -> dict[str, Any]:
        """Read compact motion timings. Use Nms inside a motion and wait_ms(N) for a separate pause."""
        from .usage import durations

        with lock:
            return durations(robot.observe(), window_ms=window_ms)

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
