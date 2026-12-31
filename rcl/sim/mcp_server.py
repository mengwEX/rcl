"""Run an RCL simulation session over MCP stdio. No hardware or TCP endpoints."""

import argparse
import os

from ..mcp_server import ACCESS, server_for
from .backend import ROBOTS, TASKS, supported
from .calibration import push_settings
from .robot import Humanoid

INSTRUCTIONS = """You control one MuJoCo episode via RCL humanoid/0.2. Observe first.
Use only enabled capabilities with durations on the 20ms grid. For compact/0.4,
read rcl_catalog for this snapshot. Copy complete paths, e.g. left.hand.move_mm(up,80).
Use newlines for sequences and parallel(a,b) only for simultaneous disjoint actions.
Set syntax="compact/0.4" on check and run. For the default syntax, chain calls after
rcl("humanoid/0.2"). Examples: .body.stand(1000ms), .left.hand.move(up,8cm,body,800ms),
.left.hand.index.curl(60%,2000ms), .left.hand.reach(goal,2000ms),
.left.hand.reach(40cm,-10cm,1m,world,linear,700ms), or
.left.hand.path(world,via(40cm,0m,1m,500ms),to(50cm,10cm,1m,800ms)).
Parallel calls use .parallel(action,action) with disjoint locks.
Use .wait(1000ms) to let the active local controller continue. Keep batches
within 10000ms and the remaining time. Check for errors before running. Observe
again after a batch. Retry on timeout with the exact ID, snapshot, syntax and source.
The RCL motion result and episode.passed are separate. An interrupted command
can coincide with a successful task. End when scene.remaining_ms is zero."""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--access", choices=ACCESS, default="control", help="Limit the registered MCP tools")
    parser.add_argument("--robot", choices=ROBOTS, default="h1hand")
    parser.add_argument("--task", choices=TASKS, default="reach")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--compensate", action="store_true")
    parser.add_argument("--fingertips", action="store_true", help="Enable H1Hand Stand index-pad translations")
    parser.add_argument("--finger-names", action="store_true", help="Offer calibrated directions for --fingertips")
    parser.add_argument("--sweep-calibration", help="Device-specific stroke JSON for Push")
    parser.add_argument("--two-hands", help="Two-hand Push policy calibration JSON")
    parser.add_argument("--camera", action="store_true", help="Expose rcl://camera/{snapshot} as a PNG")
    args = parser.parse_args()
    if not 0 <= args.seed < 2**32:
        parser.error("Seed must be in 0..4294967295")
    if not supported(args.robot, args.task):
        parser.error("G1 supports --task stand only")
    if args.camera:
        os.environ.setdefault("MUJOCO_GL", "egl")
    try:
        options = push_settings(args)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    with Humanoid(args.task, args.robot, args.seed, compensate=args.compensate, **options) as robot:
        instructions, camera = INSTRUCTIONS, None
        if args.fingertips:
            instructions += (" Index moves use the hand frame. Stand for 2000 ms first. Keep the index open. "
                             "Read the move_mm bounds and directions for each pad in the catalog.")
        if args.finger_names:
            instructions += " Use direction_names from the selected finger's move_mm call for anatomical directions."
        if args.two_hands:
            instructions += ("\nFor Push, choose left.hand.sweep or right.hand.sweep with two unquoted IDs. "
                             "One hand acts at a time. Both control the body lock. Reobserve after a stroke.")
        elif options.get("sweep"):
            instructions += ("\nThe compact left.hand.sweep(object,target) call runs alone. "
                             "Check its four waypoints, run once and observe the actual object again.")
        if args.camera:
            from functools import partial

            from .camera import capture
            camera = partial(capture, robot)
            instructions += "\nRead rcl://camera/{snapshot} with the token from the current observation for RGB."
        server_for(robot, name="RCL simulation", instructions=instructions, camera=camera,
                   access=args.access).run(transport="stdio")


if __name__ == "__main__":
    main()
