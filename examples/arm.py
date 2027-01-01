"""Standalone adapter tutorial. Both fictional arms are in-memory fixtures."""

import argparse
import json
import sys
from pathlib import Path

from rcl import RCLError
from rcl.adapter import Adapter, Feedback
from rcl.compact import COMPACT
from rcl.language import DIRECTIONS
from rcl.profiles import ARM_PROFILE

LOW, HIGH = (0.10, -0.30, 0.05), (0.60, 0.30, 0.55)
GOAL = (0.40, 0.05, 0.30)
NATIVE = ("mm", "counts")


class BenchArm:
    """A stationary TCP and a gripper. World and aligned base coincide here."""

    def __init__(self, model="mm", *, gain=1.0, move_from_mm=False):
        if model not in NATIVE or not 0 <= gain <= 1:
            raise ValueError("Invalid arm configuration")
        self.model, self.gain = model, gain
        self.move_from_mm = move_from_mm
        self.open_gap = 80 if model == "mm" else 1200
        self.raw_gap = self.open_gap
        self.raw_position = self._encode([0.30, 0, 0.25])
        self.tick = 0

    def _encode(self, position_m):
        forward, left, up = position_m
        if self.model == "mm":  # Native axes right, forward, up. Integer millimetres.
            return [round(v * 1000) for v in (-left, forward, up)]
        # Native axes up, left, forward. 50 micrometres per encoder count.
        return [round(v * 20000) for v in (up, left, forward)]

    def position(self):
        if self.model == "mm":
            right, forward, up = self.raw_position
            return [forward / 1000, -right / 1000, up / 1000]
        up, left, forward = self.raw_position
        return [forward / 20000, left / 20000, up / 20000]

    def closure(self):
        return 1 - self.raw_gap / self.open_gap

    def describe(self):
        pos = self.position()
        translation = dict(enabled=True, locks=["tool"], min_ms=100, max_ms=5000,
                           tolerance_m=0.001)
        move = dict(translation, frame="body", directions=list(DIRECTIONS), max_m=0.15)
        reach = dict(translation, frame="world", modes=["track"], low_m=list(LOW), high_m=list(HIGH))
        if self.move_from_mm:
            reach["move_from_mm"] = True
        curl = dict(enabled=True, locks=["tool.gripper"], min_ms=200, max_ms=3000,
                    min_fraction=0.0, max_fraction=1.0, tolerance_fraction=0.01)
        nodes = [
            dict(path="body", role="body", state={}, actions={}),
            dict(path="tool", role="tool", state={"position_m": pos}, actions=dict(move=move, reach=reach)),
            dict(path="tool.gripper", role="gripper", state={"fraction": self.closure()},
                 actions=dict(curl=curl)),
        ]
        scene = dict(frame="world", tick_ms=10, tick=self.tick, remaining_ms=None,
                     body_origin_m=[0, 0, 0], body_yaw_rad=0.0,
                     sites={"tool": dict(site="tcp", position_m=pos)},
                     objects={"goal": dict(role="target", position_m=list(GOAL))})
        return dict(profile=ARM_PROFILE, robot="bench-arm-" + self.model, nodes=nodes, scene=scene)

    @staticmethod
    def _target(action, position):
        if action["op"] == "move":
            delta = DIRECTIONS[action["direction"]]
            return [x + dx * action["distance_m"] for x, dx in zip(position, delta)]
        if action["op"] == "reach":
            return GOAL if "ref" in action else action["position_m"]
        return position

    def preflight(self, program):
        position = self.position()
        for i, group in enumerate(program["steps"]):
            for action in group.get("do", []):
                position = self._target(action, position)
                if not all(low <= x <= high for x, low, high in zip(position, LOW, HIGH)):
                    raise RCLError("UNREACHABLE", "Outside the calibrated volume", step=i,
                                   target=action["target"])

    def execute(self, group):
        if "wait_ms" in group:
            self.tick += group["wait_ms"] // 10
            return Feedback(group["wait_ms"])
        # All advertised resources overlap. The host rejects parallel dispatch.
        (action,) = group["do"]
        before = self.position()
        if action["op"] == "curl":
            self.raw_gap = round((1 - action["fraction"]) * self.open_gap)
            measured = self.closure()
        else:
            target = self._target(action, before)
            self.raw_position = self._encode(
                [x + self.gain * (y - x) for x, y in zip(before, target)])
            after = self.position()
            measured = ([end - start for start, end in zip(before, after)]
                        if action["op"] == "move" else after)
        self.tick += action["ms"] // 10
        return Feedback(action["ms"], (measured,))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("tree", "catalog", "check", "run", "mcp"))
    parser.add_argument("source", type=Path, nargs="?")
    parser.add_argument("--preview", action="store_true", help="Include effect schedule with check")
    parser.add_argument("--record", type=Path, help="Save the matched before, receipt and after files in a new folder")
    parser.add_argument("--with-references", action="store_true", help="Also save referenced points at later group starts")
    parser.add_argument("--syntax", choices=("rcl", COMPACT), default="rcl")
    parser.add_argument("--model", choices=NATIVE, default="mm")
    parser.add_argument("--move-from-mm", action="store_true", help="Offer one body offset from a named point")
    parser.add_argument("--access", choices=("observe", "plan", "control"), help="Limit the registered MCP tools")
    args = parser.parse_args()
    if (args.command in ("check", "run")) != bool(args.source):
        parser.error("Only check and run require a file")
    if args.record and args.command != "run":
        parser.error("--record requires run")
    if args.with_references and not args.record:
        parser.error("--with-references requires --record")
    if args.access and args.command != "mcp":
        parser.error("--access requires mcp")
    host = Adapter(BenchArm(args.model, move_from_mm=args.move_from_mm))
    if args.with_references:
        host.enable_reference_log()
    if args.command == "mcp":
        from rcl.mcp_server import server_for

        server_for(host, name="RCL bench arm", access=args.access or "control", instructions=(
            'In-memory arm/0.2 session. Observe first. Try rcl("arm/0.2").tool.reach(goal,800ms). '
            'For tool.reach(goal), read rcl_catalog and set syntax="compact/0.4" on check and run. '
            'Check actions against the returned tree. Read the measured result after every run.'
        )).run(transport="stdio")
        return 0
    result = host.catalog() if args.command == "catalog" else host.observe()
    if args.source:
        source = args.source.read_text(encoding="utf-8")
        before = result
        if args.record:
            args.record.mkdir(mode=0o700)
        snapshot = result["snapshot"]
        result = (host.check(snapshot, source, syntax=args.syntax, preview=args.preview) if args.command == "check"
                  else host.run("example", snapshot, source, syntax=args.syntax))
        if args.record:
            records = dict(before=before, receipt=result, after=host.observe())
            if args.with_references:
                records["references"] = host.reference_log("example")
            for name, data in records.items():
                with (args.record / f"{name}.json").open("x", encoding="utf-8") as out:
                    print(json.dumps(data, indent=2, allow_nan=False), file=out)
    print(json.dumps(result, indent=2, allow_nan=False))
    return {"rejected": 2, "failed": 3}.get(result.get("status"), 0)


if __name__ == "__main__":
    sys.exit(main())
