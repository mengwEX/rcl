"""Command-line control and a persistent JSON Lines tool interface."""

import argparse
import json
import sys
from pathlib import Path

from ..__main__ import print_tree
from ..compact import COMPACT
from ..language import PROFILE, SCENE_PROFILE, RCLError
from . import Humanoid
from .backend import ROBOTS, TASKS, supported
from .calibration import push_settings


def serve(robot, src, dst):
    """Read exactly one JSON object per line. A malformed request never steps."""
    for raw in src:
        try:
            request = json.loads(raw)
            if not isinstance(request, dict):
                raise ValueError("Expected a JSON object")
            method = request["method"]
            if method == "observe":
                reply = robot.observe()
            elif method == "catalog":
                reply = robot.catalog()
            elif method == "durations":
                if request.keys() - {"method", "window_ms"}:
                    raise ValueError("durations only accepts window_ms")
                reply = robot.durations(window_ms=request.get("window_ms"))
            elif method == "scene":
                reply = robot.scene()
            elif method in ("check", "compare", "run"):
                snap, code = request["snapshot"], request["source"]
                if not isinstance(snap, str) or not isinstance(code, str):
                    raise ValueError("Expected strings for snapshot and source")
                syntax = request.get("syntax", "rcl")
                if method == "check":
                    reply = robot.check(snap, code, syntax=syntax, preview=request.get("preview", False))
                elif method == "compare":
                    reply = robot.compare(snap, code, request["reference"], syntax=syntax,
                                          reference_syntax=request.get("reference_syntax"))
                else:
                    reply = robot.run(request["request_id"], snap, code, syntax=syntax)
            else:
                raise ValueError("Unknown method")
        except RCLError as exc:
            reply = {"status": "rejected", "error": exc.detail}
        except (KeyError, TypeError, ValueError) as exc:
            reply = {"status": "rejected", "error": {"code": "INPUT", "message": str(exc)}}
        print(json.dumps(reply, ensure_ascii=False, allow_nan=False), file=dst, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["tree", "catalog", "durations", "check", "run", "serve"])
    parser.add_argument("--window-ms", type=int, help="Consumer window for durations, in ms")
    parser.add_argument("source", nargs="?", help="UTF-8 RCL file or - for stdin")
    parser.add_argument("--preview", action="store_true", help="Include effect schedule with check")
    parser.add_argument("--syntax", choices=("rcl", COMPACT), default="rcl")
    parser.add_argument("--robot", choices=ROBOTS, default="h1hand")
    parser.add_argument("--task", choices=TASKS, default="reach")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--profile", choices=(PROFILE, SCENE_PROFILE), default=SCENE_PROFILE)
    parser.add_argument("--compensate", action="store_true", help="Enable bounded integral correction")
    parser.add_argument("--fingertips", action="store_true", help="Enable H1Hand Stand index-pad translations")
    parser.add_argument("--finger-names", action="store_true", help="Offer calibrated directions for --fingertips")
    hands = parser.add_mutually_exclusive_group()
    hands.add_argument("--hold-hands", action="store_true", help="G1 Stand feedback on hand positions during waits")
    hands.add_argument("--hold-hand-poses", action="store_true", help="Also track hand orientation on G1 waits")
    parser.add_argument("--sweep-calibration", type=Path, help="Device-specific stroke JSON for Push")
    parser.add_argument("--two-hands", type=Path, help="Two-hand Push policy calibration JSON")
    parser.add_argument("--json", action="store_true", help="Emit entire tree as JSON")
    args = parser.parse_intermixed_args()
    if not 0 <= args.seed < 2**32:
        parser.error("Seed must be in 0..4294967295")
    if (args.command in ("run", "check")) != bool(args.source):
        parser.error("Only run and check require a source file")
    if args.window_ms is not None and args.command != "durations":
        parser.error("--window-ms requires durations")
    if not supported(args.robot, args.task):
        parser.error("G1 supports --task stand only")
    if (args.hold_hands or args.hold_hand_poses) and (args.robot, args.task) != ("g1", "stand"):
        parser.error("Hand feedback requires --robot g1 --task stand")
    try:
        options = push_settings(args)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    with Humanoid(args.task, args.robot, args.seed, args.profile, args.compensate,
                  hold_hands=args.hold_hands, hold_hand_poses=args.hold_hand_poses, **options) as robot:
        if args.command == "serve":
            serve(robot, sys.stdin, sys.stdout)
            return 0
        tree = robot.observe()
        if args.command == "catalog":
            result = robot.catalog()
        elif args.command == "durations":
            try:
                result = robot.durations(window_ms=args.window_ms)
            except RCLError as exc:
                result = dict(status="rejected", error=exc.detail)
        elif args.command == "tree":
            if not args.json:
                print_tree(tree)
                print(json.dumps(robot.scene(), indent=2))
                return 0
            result = tree
        else:
            source = sys.stdin.read() if args.source == "-" else Path(args.source).read_text("utf-8")
            if args.command == "check":
                result = robot.check(tree["snapshot"], source, syntax=args.syntax, preview=args.preview)
            else:
                result = robot.run("cli", tree["snapshot"], source, syntax=args.syntax)
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        return {"rejected": 2, "failed": 3, "interrupted": 4}.get(result.get("status"), 0)


if __name__ == "__main__":
    sys.exit(main())
