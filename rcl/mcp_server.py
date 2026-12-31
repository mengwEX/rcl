"""Bind any single-writer RCL host to MCP stdio."""

from threading import Lock
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ResourceNotFoundError
from mcp.types import ToolAnnotations
from pydantic import Field

from .language import MAX_MS

Window = Annotated[int, Field(strict=True, ge=1, le=MAX_MS)]
ACCESS = ("observe", "plan", "control")


def role_servers(robot, *, name="RCL", instructions=None, camera=None):
    """Build three tool sets for one session with one shared observation and dispatch lock."""
    lock = Lock()
    return {role: server_for(robot, name=f"{name} {role}", instructions=instructions,
                             camera=camera, access=role, lock=lock) for role in ACCESS}


def server_for(robot, *, name="RCL", instructions=None, camera=None, access="control", lock=None):
    """Bind one trusted transport. Share the lock across every binding to a single robot."""
    if access not in ACCESS:
        raise ValueError("Expected observe, plan or control access")
    if access != "control":
        instructions = ("Read rcl_observe, rcl_catalog and rcl_durations for the same snapshot. "
                        "This connection cannot dispatch actions.")
        if access == "plan":
            instructions += " Use rcl_check and rcl_compare to preflight programs without motion."
        if camera is not None:
            instructions += " The current image is available at rcl://camera/{snapshot}."
    server = MCPServer(name, instructions=instructions, log_level="WARNING")
    if lock is None:
        lock = Lock()
    read = ToolAnnotations(read_only_hint=True)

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

    @server.tool(annotations=read)
    def rcl_observe() -> dict[str, Any]:
        """Read snapshot, body capabilities, scene objects and current time budget."""
        with lock:
            return robot.observe()

    @server.tool(annotations=read)
    def rcl_catalog() -> dict[str, Any]:
        """List compact/0.4 signatures, frames, locks and default times for this snapshot."""
        with lock:
            return robot.catalog()

    @server.tool(annotations=read)
    def rcl_durations(window_ms: Window | None = None) -> dict[str, Any]:
        """Read compact motion timings. Use Nms inside a motion and wait_ms(N) for a separate pause."""
        from .usage import durations

        with lock:
            return durations(robot.observe(), window_ms=window_ms)

    # Do not register unavailable tools. An annotation alone is a client hint.
    if access == "observe":
        return server

    @server.tool(annotations=read)
    def rcl_check(snapshot: str, source: str, syntax: str = "rcl", preview: bool = False) -> dict[str, Any]:
        """Check rcl or compact/0.4. preview=true adds planned effects or an available rejection diagnostic."""
        with lock:
            return robot.check(snapshot, source, syntax=syntax, preview=preview)

    @server.tool(annotations=read)
    def rcl_compare(snapshot: str, source: str, reference: str, syntax: str = "rcl",
                    reference_syntax: str | None = None) -> dict[str, Any]:
        """Preflight both plans and compare their actions without dispatch. Agreement cannot verify intent."""
        with lock:
            return robot.compare(snapshot, source, reference, syntax=syntax, reference_syntax=reference_syntax)

    if access == "plan":
        return server

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def rcl_run(request_id: str, snapshot: str, source: str, syntax: str = "rcl") -> dict[str, Any]:
        """Run rcl or compact/0.4 once. Retry only with the same ID, snapshot, syntax and source."""
        with lock:
            return robot.run(request_id, snapshot, source, syntax=syntax)

    return server
