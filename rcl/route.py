"""Client-side named routes. Each leg needs a fresh ordinary RCL check and run."""

import json
import math
import re
from dataclasses import dataclass

from .checker import validate
from .compact import catalog, expand
from .conformance import check_tree
from .language import MAX_MS, NAME, RCLError, check_source, compile_rcl
from .profiles import MOBILE_PROFILE

MAX_LEGS = 8
CALL = re.compile(r"body\.route(_hold)?\(([^()\n]*)\)")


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
    hold_ms: int = 0

    def preview(self):
        legs = [f"body.go({ref})" for ref in self.refs]
        if self.hold_ms:
            legs.append(f"wait_ms({self.hold_ms})")
        return dict(status="valid", planned_ms=len(self.refs)*self.leg_ms+self.hold_ms,
                    leg_ms=self.leg_ms, legs=legs)

    def next_call(self, tree, receipts):
        """Return the next compact call, or None after the last verified arrival."""
        scene = tree["scene"]
        baseline, tolerance = _device(tree, self.refs)
        if baseline != self.device:
            raise RCLError("STALE", "Device capabilities or a route landmark changed")
        legs = self.preview()["legs"]
        if len(receipts) > len(legs):
            raise RCLError("STALE", "Unexpected extra receipt")
        snap = self.snapshot
        elapsed = 0
        seen = {snap}
        for i, reply in enumerate(receipts):
            if reply.get("status") != "succeeded":
                raise RCLError("ROUTE_STOP", "Observe and replan after an unsuccessful leg", step=i)
            holding = i == len(self.refs)
            ms = self.hold_ms if holding else self.leg_ms
            if (reply.get("before") != snap or not reply.get("after") or reply["after"] in seen
                    or reply.get("elapsed_ms") != ms or not isinstance(reply.get("reports"), list)
                    or len(reply["reports"]) != (0 if holding else 1)):
                raise RCLError("STALE", "Wrong receipt sequence", step=i)
            elapsed += ms
            snap = reply["after"]
            seen.add(snap)
            if holding:
                continue
            report = reply["reports"][0]
            action = report["action"]
            goal = scene["objects"][self.refs[i]]["position_m"][:2]
            if (action != dict(target="body", op="go", ref=self.refs[i], ms=self.leg_ms, frame="world")
                    or report["status"] != "succeeded" or report["goal"] != goal or report["unit"] != "m"
                    or report["tolerance"] != tolerance or not math.dist(report["actual"], goal) <= tolerance):
                raise RCLError("ROUTE_STOP", "A measured arrival is missing", step=i)
        n = len(receipts)
        if (tree["snapshot"] != snap or (scene["tick"]-self.tick)*scene["tick_ms"] != elapsed
                or scene["remaining_ms"] != self.remaining_ms-elapsed):
            raise RCLError("STALE", "Another operation or clock change interrupted the route")
        if 0 < n <= len(self.refs) and receipts[-1]["reports"][0]["actual"] != scene["body_origin_m"][:2]:
            raise RCLError("STALE", "The measured body position changed")
        if n == len(legs):
            return None
        call = legs[n]
        validate(compile_rcl(expand(call, tree)), tree)
        return call


def prepare(source, tree, *, allow_hold=False):
    """Validate the entire client plan against the current RCL tree without moving."""
    check_source(source)
    match = CALL.fullmatch(source.strip())
    if not match or (match[1] and not allow_hold):
        raise RCLError("SYNTAX", "Write one body.route call with literal point IDs")
    refs = tuple(item.strip() for item in match[2].split(","))
    if not 2 <= len(refs) <= MAX_LEGS or not all(NAME.fullmatch(k) for k in refs):
        raise RCLError("ARITY", "A route takes two to eight unquoted point IDs")
    device, _ = _device(tree, refs)
    ms = catalog(tree)["calls"]["body.go"]["ms"]
    for ref in refs:
        validate(compile_rcl(expand(f"body.go({ref})", tree)), tree)
    scene = tree["scene"]
    if scene["remaining_ms"] is None or ms*len(refs) > scene["remaining_ms"]:
        raise RCLError("BUDGET", "Route exceeds the remaining episode time")
    hold = 0
    if match[1]:
        hold = scene["remaining_ms"]-ms*len(refs)
        if not 0 < hold <= MAX_MS:
            raise RCLError("BUDGET", "A route hold needs time for one final bounded wait")
        validate(compile_rcl(expand(f"wait_ms({hold})", tree)), tree)
    return Route(tree["snapshot"], scene["tick"], scene["remaining_ms"], ms, refs, device, hold)
