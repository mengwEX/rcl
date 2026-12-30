"""Client-side named routes. Each leg needs a fresh ordinary RCL check and run."""

import json
import math
import re
from dataclasses import dataclass

from .checker import validate
from .compact import catalog, expand
from .conformance import check_tree
from .language import NAME, RCLError, check_source, compile_rcl
from .profiles import MOBILE_PROFILE

MAX_LEGS = 8
CALL = re.compile(r"body\.route\(([^()\n]*)\)")


def _device(tree, refs):
    check_tree(tree)
    scene = tree["scene"]
    cap = next((n["actions"].get("go") for n in tree["nodes"] if n["path"] == "body"), None)
    if tree["profile"] != MOBILE_PROFILE or not cap or not cap["enabled"]:
        raise RCLError("UNSUPPORTED", "Routes require an enabled mobile base")
    if any(ref not in scene["objects"] for ref in refs):
        raise RCLError("NO_REFERENCE", "A route landmark is absent")
    state = [tree["robot"], tree["profile"], cap, scene["frame"], scene["tick_ms"],
             [scene["objects"][ref] for ref in refs]]
    return json.dumps(state, sort_keys=True, separators=(",", ":"), allow_nan=False), cap["tolerance_m"]


@dataclass(frozen=True)
class Route:
    """A bounded sequence of stationary references, never a multi-leg dispatch token."""

    snapshot: str
    tick: int
    remaining_ms: int
    leg_ms: int
    refs: tuple
    device: str

    def preview(self):
        return dict(status="valid", planned_ms=len(self.refs)*self.leg_ms, leg_ms=self.leg_ms,
                    legs=[f"body.go({ref})" for ref in self.refs])

    def next_call(self, tree, receipts):
        """Return the next compact call, or None after the last verified arrival."""
        scene = tree["scene"]
        baseline, tolerance = _device(tree, self.refs)
        if baseline != self.device:
            raise RCLError("STALE", "Device capabilities or a route landmark changed")
        if len(receipts) > len(self.refs):
            raise RCLError("STALE", "Unexpected extra receipt")
        snap = self.snapshot
        ticks = self.leg_ms//scene["tick_ms"]
        seen = {snap}
        for i, reply in enumerate(receipts):
            if reply.get("status") != "succeeded":
                raise RCLError("ROUTE_STOP", "Observe and replan after an unsuccessful leg", step=i)
            if (reply.get("before") != snap or not reply.get("after") or reply["after"] in seen
                    or reply.get("elapsed_ms") != self.leg_ms or len(reply.get("reports", [])) != 1):
                raise RCLError("STALE", "Wrong receipt sequence", step=i)
            report = reply["reports"][0]
            action = report["action"]
            goal = scene["objects"][self.refs[i]]["position_m"][:2]
            if (action != dict(target="body", op="go", ref=self.refs[i], ms=self.leg_ms, frame="world")
                    or report["status"] != "succeeded" or report["goal"] != goal or report["unit"] != "m"
                    or report["tolerance"] != tolerance or not math.dist(report["actual"], goal) <= tolerance):
                raise RCLError("ROUTE_STOP", "A measured arrival is missing", step=i)
            snap = reply["after"]
            seen.add(snap)
        n = len(receipts)
        if (tree["snapshot"] != snap or scene["tick"] != self.tick+n*ticks
                or scene["remaining_ms"] != self.remaining_ms-n*self.leg_ms):
            raise RCLError("STALE", "Another operation or clock change interrupted the route")
        if n and receipts[-1]["reports"][0]["actual"] != scene["body_origin_m"][:2]:
            raise RCLError("STALE", "The measured body position changed")
        if n == len(self.refs):
            return None
        call = f"body.go({self.refs[n]})"
        validate(compile_rcl(expand(call, tree)), tree)
        return call


def prepare(source, tree):
    """Validate the entire client plan against the current RCL tree without moving."""
    check_source(source)
    match = CALL.fullmatch(source.strip())
    if not match:
        raise RCLError("SYNTAX", "Write one body.route call with literal point IDs")
    refs = tuple(item.strip() for item in match.group(1).split(","))
    if not 2 <= len(refs) <= MAX_LEGS or not all(NAME.fullmatch(k) for k in refs):
        raise RCLError("ARITY", "A route takes two to eight unquoted point IDs")
    device, _ = _device(tree, refs)
    ms = catalog(tree)["calls"]["body.go"]["ms"]
    for ref in refs:
        validate(compile_rcl(expand(f"body.go({ref})", tree)), tree)
    scene = tree["scene"]
    if scene["remaining_ms"] is None or ms*len(refs) > scene["remaining_ms"]:
        raise RCLError("BUDGET", "Route exceeds the remaining episode time")
    return Route(tree["snapshot"], scene["tick"], scene["remaining_ms"], ms, refs, device)
