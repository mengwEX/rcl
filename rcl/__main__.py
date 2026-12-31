"""Local RCL CLI. Each invocation creates a new mock session."""

import argparse
import json
import sys
from pathlib import Path

from . import MockRobot, RCLError, compile_rcl
from .compact import COMPACT, expand
from .humanoid import MODELS, SUPPORTS
from .language import MAX_BYTES


def print_tree(tree):
    """Share repeated capability descriptions without changing node paths."""
    print(f'{tree["robot"]}  {tree["profile"]}  snapshot={tree["snapshot"]}')
    definitions = {}
    lines = []
    for node in tree["nodes"]:
        path = node["path"]
        depth = 0 if path == "body" else 1 + path.count(".")
        parts = [path, f'({node["role"]})']
        for name, cap in node["actions"].items():
            if not cap["enabled"]:
                parts.append(f'{name}[disabled:{cap["reason"]}]')
                continue
            fields = [name, f'{cap["min_ms"]}..{cap["max_ms"]}ms']
            for key, value in cap.items():
                if key in ("enabled", "min_ms", "max_ms"):
                    continue
                if key == "locks":
                    value = ["self" if lock == path else lock for lock in value]
                if isinstance(value, list):
                    value = ",".join(map(str, value))
                fields.append(f"{key}={value}")
            key = " ".join(fields)
            label = definitions.setdefault(key, len(definitions) + 1)
            parts.append(f"{name}#{label}")
        if node["state"]:
            parts.append(json.dumps(node["state"], separators=(",", ":")))
        lines.append("  " * depth + " ".join(parts))
    print(*lines, sep="\n")
    print("\nCapabilities (self = target path)")
    for definition, label in definitions.items():
        print(f"#{label} {definition}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("tree", "catalog", "durations", "compile", "check", "run"))
    parser.add_argument("--window-ms", type=int, help="Consumer window for durations, in ms")
    parser.add_argument("file", nargs="?", help="UTF-8 RCL source or - for stdin")
    parser.add_argument("--preview", action="store_true", help="Include effect schedule with check")
    parser.add_argument("--syntax", choices=("rcl", COMPACT), default="rcl")
    parser.add_argument("--model", choices=MODELS, default="dex")
    parser.add_argument("--support", choices=SUPPORTS, default="both")
    parser.add_argument("--gain", type=float, default=1, help="Mock linear travel ratio 0..1")
    parser.add_argument("--json", action="store_true", help="Show full tree as JSON")
    args = parser.parse_intermixed_args()
    if (args.command in ("tree", "catalog", "durations")) != (args.file is None):
        parser.error("Only tree, catalog and durations take no file")
    if args.window_ms is not None and args.command != "durations":
        parser.error("--window-ms requires durations")
    try:
        robot = MockRobot(args.model, args.support, args.gain)
        tree = robot.observe()
        if args.command == "catalog":
            result = robot.catalog()
        elif args.command == "durations":
            result = robot.durations(window_ms=args.window_ms)
        elif args.command == "tree":
            if not args.json:
                print_tree(tree)
                return 0
            result = tree
        else:
            if args.file == "-":
                data = sys.stdin.buffer.read(MAX_BYTES + 1)
            else:
                with Path(args.file).open("rb") as stream:
                    data = stream.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise RCLError("BUDGET", "Source exceeds 16384 bytes")
            source = data.decode("utf-8")
            if args.command == "compile":
                result = compile_rcl(expand(source, tree) if args.syntax == COMPACT else source)
            elif args.command == "check":
                result = robot.check(tree["snapshot"], source, syntax=args.syntax, preview=args.preview)
            else:
                result = robot.run("cli", tree["snapshot"], source, syntax=args.syntax)
    except RCLError as exc:
        result = dict(status="rejected", error=exc.detail)
    except (OSError, ValueError) as exc:
        result = dict(status="rejected", error=dict(code="INPUT", message=str(exc)))
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return {"rejected": 2, "failed": 3}.get(result.get("status"), 0)


if __name__ == "__main__":
    sys.exit(main())
