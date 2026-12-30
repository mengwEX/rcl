"""Client plan for explicit late binding to observed tags on stationary landmarks."""

import json
import re
from dataclasses import dataclass, replace

from .adapter import _report
from .checker import validate
from .compact import COMPACT, catalog, expand
from .conformance import check_tree
from .language import NAME, RCLError, check_source, compile_rcl
from .profiles import MOBILE_PROFILE
from .references import resolve, selectors
from .route import MAX_LEGS

CALL = re.compile(r"body\.visit\(([^()\n]+)\)")


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _device(tree):
    check_tree(tree)
    scene = tree["scene"]
    action = next((n["actions"].get("go") for n in tree["nodes"] if n["path"] == "body"), None)
    if tree["profile"] != MOBILE_PROFILE or not action or not action["enabled"]:
        raise RCLError("UNSUPPORTED", "Visit needs an enabled mobile base")
    points = {k: {a: v for a, v in point.items() if a != "tags"}
              for k, point in scene["objects"].items() if point["role"] == "target"}
    identity = [tree["robot"], tree["profile"], action, scene["frame"], scene["tick_ms"],
                scene["sites"]["body"]["site"], points]
    return _encode(identity), action


def _binding(tree, selector, ms):
    ref = resolve(selector, "target", tree["scene"]["objects"], True)
    source = f"body.go({ref})"
    program = compile_rcl(expand(source, tree))
    if validate(program, tree) != ms:
        raise RCLError("STALE", "Default travel duration changed")
    return source, program["steps"][0]["do"][0]


@dataclass(frozen=True)
class Visit:
    selectors: tuple
    initial_calls: tuple
    leg_ms: int
    device: str
    observation: str
    seen: tuple
    index: int = 0

    def preview(self):
        """Only the first call is bound. A later call may differ from its initial projection."""
        return dict(status="valid", planned_ms=self.leg_ms*len(self.selectors), leg_ms=self.leg_ms,
                    selectors=list(self.selectors), initial_calls=list(self.initial_calls), binding="per_leg")

    def current(self, tree):
        if self.observation != _encode(tree):
            raise RCLError("STALE", "Travel interrupted by another observation")
        if self.index == len(self.selectors):
            return None
        return _binding(tree, self.selectors[self.index], self.leg_ms)

    def advance(self, before, receipt, after):
        current = self.current(before)
        if not current or receipt.get("status") != "succeeded":
            raise RCLError("ROUTE_STOP", "Expected a successful travel leg", step=self.index)
        device, cap = _device(after)
        s, t = before["scene"], after["scene"]
        if (device != self.device or receipt.get("before") != before["snapshot"] or
                receipt.get("after") != after["snapshot"] or after["snapshot"] in self.seen or
                receipt.get("elapsed_ms") != self.leg_ms or
                (t["tick"]-s["tick"])*t["tick_ms"] != self.leg_ms or
                t["remaining_ms"] != s["remaining_ms"]-self.leg_ms):
            raise RCLError("STALE", "Travel clock, receipt, device or landmark changed", step=self.index)
        _, action = current
        bound = resolve(self.selectors[self.index], "target", t["objects"], True)
        if bound != action["ref"]:
            raise RCLError("STALE", "Active tag changed during travel", step=self.index)
        measured = _report(0, action, cap, s, t["body_origin_m"][:2])
        if measured["status"] != "succeeded" or receipt.get("reports") != [measured]:
            raise RCLError("ROUTE_STOP", "A verified arrival is missing", step=self.index)
        return replace(self, observation=_encode(after), seen=(*self.seen, after["snapshot"]), index=self.index+1)


def prepare(source, tree, *, slots=MAX_LEGS):
    check_source(source)
    match = CALL.fullmatch(source.strip())
    if not match:
        raise RCLError("SYNTAX", "Write one body.visit call using explicit tags")
    selectors = tuple(k.strip() for k in match[1].split(","))
    if (not 1 <= len(selectors) <= MAX_LEGS or
            any(not k.startswith("@") or not NAME.fullmatch(k[1:]) for k in selectors)):
        raise RCLError("ARITY", "Visit takes one to eight @tag arguments")
    device, _ = _device(tree)
    remaining = tree["scene"]["remaining_ms"]
    ms = catalog(tree)["calls"]["body.go"]["ms"]
    if type(slots) is not int or len(selectors) > slots or remaining is None or len(selectors)*ms > remaining:
        raise RCLError("BUDGET", "Visit exceeds dispatch slots or the remaining clock")
    calls = tuple(_binding(tree, k, ms)[0] for k in selectors)
    return Visit(selectors, calls, ms, device, _encode(tree), (tree["snapshot"],))


def options(tree, *, slots=MAX_LEGS):
    """Advertise exact argument tokens that resolve to one currently valid visit target."""
    _device(tree)
    if type(slots) is not int or slots < 0:
        raise RCLError("BUDGET", "Expected a nonnegative dispatch budget")
    remaining = tree["scene"]["remaining_ms"]
    ms = catalog(tree)["calls"]["body.go"]["ms"]
    limit = min(MAX_LEGS, slots, (remaining or 0)//ms)
    accepted = []
    if limit:
        for token in selectors(tree, "target"):
            try:
                _binding(tree, token, ms)
            except RCLError:
                continue
            accepted.append(token)
    return dict(tokens=accepted, max_tags=limit if accepted else 0, ms_per_tag=ms)


def dispatch(raw, tree, slots, request):
    """Resolve the next explicit tag only at a checked dispatch boundary."""
    legs, preview = [], None
    try:
        plan = prepare(raw, tree, slots=slots)
        preview = plan.preview()
        while (current := plan.current(tree)) is not None:
            source, _ = current
            args = dict(snapshot=tree["snapshot"], source=source, syntax=COMPACT)
            check = yield "check", dict(args, preview=True)
            entry = dict(selector=plan.selectors[plan.index], source=source, check=check)
            legs.append(entry)
            if check["status"] != "valid":
                return dict(status="failed" if len(legs) > 1 else "rejected", error=check["error"],
                            preview=preview, legs=legs)
            request_id = f"{request}-{len(legs)}"
            receipt = yield "run", dict(args, request_id=request_id)
            entry["receipt"] = receipt
            latest = yield "observe", {}
            entry["after"] = latest
            if receipt.get("request_id") != request_id:
                raise RCLError("STALE", "Unexpected visit receipt", step=plan.index)
            if receipt["status"] != "succeeded":
                return dict(status=receipt["status"], error=receipt.get("error"), preview=preview, legs=legs)
            plan = plan.advance(tree, receipt, latest)
            tree = latest
        return dict(status="succeeded", preview=preview, legs=legs)
    except RCLError as exc:
        return dict(status="failed" if legs else "rejected", error=exc.detail, preview=preview, legs=legs)
