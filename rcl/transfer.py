"""Client plans for observed pick/place pairs. The device never accepts a plan as one batch."""

import json
import math
import re
from dataclasses import dataclass, replace

from . import handling
from .adapter import _report
from .checker import validate
from .compact import COMPACT, QUOTED_NAME, expand
from .conformance import check_tree
from .language import NAME, RCLError, check_source, compile_rcl

MAX_PAIRS = 3
CALL = re.compile(r"([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*)\.transfer\(([^()\n]*)\)")


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _device(tree, tool, pairs):
    check_tree(tree)
    node = next((n for n in tree["nodes"] if n["path"] == tool), None)
    if not node or "handling" not in node:
        raise RCLError("UNSUPPORTED", "Transfer needs a calibrated handling tool", target=tool)
    grip, _, _, _ = handling.capabilities(tree, node)
    scene = tree["scene"]
    for pair in pairs:
        for name, role in zip(pair, ("object", "target")):
            obj = scene["objects"].get(name)
            if not obj:
                raise RCLError("NO_REFERENCE", f"Missing point {name}")
            if obj["role"] != role:
                raise RCLError("ROLE", f"Expected {role} ID in transfer", target=tool)
        if scene["objects"][pair[1]].get("anchor", {}).get("object") == pair[0]:
            raise RCLError("SELF_REFERENCE", "Cannot move a load to its own attached target", target=pair[1])
    identity = [tree["robot"], tree["profile"], scene["frame"], scene["tick_ms"],
                scene["sites"][tool]["site"], node["actions"], node["handling"], grip["actions"],
                {k: obj["anchor"] for k, obj in scene["objects"].items() if "anchor" in obj},
                {k: sorted(obj["tags"]) for k, obj in scene["objects"].items() if "tags" in obj}]
    return _encode(identity), node, grip


def _empty(tree, item, target, radius):
    points = tree["scene"]["objects"]
    xyz = points[target]["position_m"]
    if any(name != item and obj["role"] == "object" and math.dist(obj["position_m"], xyz) <= radius
           for name, obj in points.items()):
        raise RCLError("OCCUPIED", "Another object is already near the destination", target=target)


def _measured(tree, step, action, report):
    """Use the same reporter as the adapter, including clamp samples and path segments."""
    nodes = {n["path"]: n for n in tree["nodes"]}
    op = action["op"]
    cap = nodes[action["target"]]["actions"][op]
    try:
        if op == "clamp":
            value = report["gap_samples_m"]
        elif op == "press":
            value = report["active_samples"]
            if "contact_window_ms" in cap:
                value = dict(active_samples=value, contact_samples=report["contact_samples"])
        elif op == "path":
            value = report["measurements"]
            if (len(value) != len(action["points"]) or
                    any(m["elapsed_ms"] != p["ms"] for m, p in zip(value, action["points"])) or
                    any(m["error_m"] > cap["max_via_error_m"] for m in value[:-1])):
                return False
        else:
            value = report["actual"]
        expected = _report(step, action, cap, tree["scene"], value)
        return expected["status"] == "succeeded" and expected == report
    except (KeyError, TypeError, ValueError, IndexError):
        return False


@dataclass(frozen=True)
class Transfer:
    """Advance only with the matching successful receipt and the next measured snapshot."""

    tool: str
    pairs: tuple
    durations: tuple
    device: str
    observation: str
    seen: tuple
    index: int = 0

    def preview(self):
        legs = [f"{self.tool}.{verb}({ref})" for pair in self.pairs
                for verb, ref in zip(("pick", "place"), pair)]
        return dict(status="valid", planned_ms=sum(self.durations), legs=legs, durations_ms=list(self.durations))

    def next_call(self, tree):
        if self.observation != _encode(tree):
            raise RCLError("STALE", "Transfer interrupted by a different observation")
        if self.index == len(self.durations):
            return None
        item, target = self.pairs[self.index//2]
        _, node, _ = _device(tree, self.tool, self.pairs)
        _empty(tree, item, target, node["handling"]["capture_m"])
        source = self.preview()["legs"][self.index]
        ms = validate(compile_rcl(expand(source, tree)), tree)
        if ms != self.durations[self.index]:
            raise RCLError("STALE", "Handling time changed")
        return source

    def advance(self, before, receipt, after):
        source = self.next_call(before)
        if source is None or receipt.get("status") != "succeeded":
            raise RCLError("TRANSFER_STOP", "No further action without a successful leg", step=self.index)
        device, node, grip = _device(after, self.tool, self.pairs)
        s, t = before["scene"], after["scene"]
        ms = self.durations[self.index]
        if (device != self.device or receipt.get("before") != before["snapshot"]
                or receipt.get("after") != after["snapshot"] or after["snapshot"] in self.seen
                or receipt.get("elapsed_ms") != ms or (t["tick"]-s["tick"])*t["tick_ms"] != ms
                or t["remaining_ms"] != s["remaining_ms"]-ms):
            raise RCLError("STALE", "Transfer receipt, device or clock changed", step=self.index)
        steps = compile_rcl(expand(source, before))["steps"]
        reports = receipt.get("reports")
        if (not isinstance(reports, list) or len(reports) != len(steps) or
                not all(_measured(before, i, step["do"][0], r) for i, (step, r) in enumerate(zip(steps, reports)))):
            raise RCLError("TRANSFER_STOP", "Missing or mismatched measured action", step=self.index)
        item, target = self.pairs[self.index//2]
        initial = s["objects"][item]["position_m"]
        position = t["objects"][item]["position_m"]
        goal = s["objects"][target]["position_m"]
        radius = node["handling"]["capture_m"]
        if math.dist(t["objects"][target]["position_m"], goal) > radius:
            raise RCLError("STALE", "Destination shifted during handling", target=target)
        if self.index % 2 == 0:
            height = position[2]-initial[2]
            if handling.nearby(after, node) != [item] or height < node["handling"]["lift_mm"]/2000:
                raise RCLError("LOAD", "Expected one nearby raised load in the jaws", target=item)
        else:
            gap = grip["state"]["gap_m"]
            actions = grip["actions"]
            if (gap <= actions["clamp"]["max_gap_m"] or
                    grip["state"]["fraction"] > actions["curl"]["tolerance_fraction"] or
                    math.dist(position, goal) > radius):
                raise RCLError("RELEASE", "Expected open jaws and the object near the target", target=item)
        return replace(self, index=self.index+1, observation=_encode(after), seen=(*self.seen, after["snapshot"]))


def _ids(args, tree):
    ids = []
    for token in args.split(","):
        ref = token.strip()
        quoted = QUOTED_NAME.fullmatch(ref) if tree.get("quoted_names") else None
        if not NAME.fullmatch(ref) and not quoted:
            raise RCLError("ARITY", "Transfer requires literal scene IDs")
        ids.append(quoted[1] if quoted else ref)
    return ids


def prepare(source, tree, *, slots=2*MAX_PAIRS, max_pairs=MAX_PAIRS):
    """Check all names, roles, current geometry and the total budget before the first pick."""
    check_source(source)
    match = CALL.fullmatch(source.strip())
    if not match:
        raise RCLError("SYNTAX", "Write a single tool.transfer call with object,target pairs")
    tool, args = match.groups()
    ids = _ids(args, tree)
    if (type(max_pairs) is not int or not 1 <= max_pairs <= MAX_PAIRS or
            len(ids) % 2 or not 2 <= len(ids) <= 2*max_pairs):
        raise RCLError("ARITY", "Expected one or more supported object,target pairs")
    if type(slots) is not int or len(ids) > slots:
        raise RCLError("BUDGET", "Transfer exceeds available dispatch slots")
    pairs = tuple(zip(ids[::2], ids[1::2]))
    device, node, _ = _device(tree, tool, pairs)
    ms = []
    for pair in pairs:
        for verb, name in zip(("pick", "place"), pair):
            steps = handling._geometry(tree, node, verb, name)
            program = compile_rcl(f'rcl("{tree["profile"]}").{steps}')
            ms.append(validate(program, tree))
    remaining = tree["scene"]["remaining_ms"]
    if remaining is None or sum(ms) > remaining:
        raise RCLError("BUDGET", "Transfer requires sufficient time on a finite clock")
    plan = Transfer(tool, pairs, tuple(ms), device, _encode(tree), (tree["snapshot"],))
    plan.next_call(tree)
    return plan


def dispatch(source, tree, slots, request, *, max_pairs=MAX_PAIRS, prior_snapshots=()):
    """Yield ordinary check/run/observe requests. A transport exception terminates the plan."""
    legs, preview, plan = [], None, None
    try:
        if type(slots) is not int or slots <= 0:
            raise RCLError("BUDGET", "No remaining dispatch slots")
        check_source(source)
        if ".transfer" in source:
            plan = prepare(source, tree, slots=slots, max_pairs=max_pairs)
            if prior_snapshots:
                plan = replace(plan, seen=(*prior_snapshots, *plan.seen))
            preview = plan.preview()
        while True:
            call = source if plan is None else plan.next_call(tree)
            if call is None:
                return dict(status="succeeded", preview=preview, legs=legs)
            args = dict(source=call, snapshot=tree["snapshot"], syntax=COMPACT)
            check = yield "check", dict(args, preview=True)
            item = dict(source=call, check=check)
            legs.append(item)
            if check["status"] != "valid":
                status = "rejected" if len(legs) == 1 else "failed"
                return dict(status=status, error=check["error"], preview=preview, legs=legs)
            key = f"{request}-{len(legs)}"
            receipt = yield "run", dict(args, request_id=key)
            item["receipt"] = receipt
            item["after"] = after = yield "observe", {}
            if receipt.get("request_id") != key:
                raise RCLError("STALE", "Receipt belongs to a different request")
            if plan is None or receipt["status"] != "succeeded":
                return dict(status=receipt["status"], error=receipt.get("error"), preview=preview, legs=legs)
            plan = plan.advance(tree, receipt, after)
            tree = after
    except RCLError as exc:
        return dict(status="failed" if legs else "rejected", preview=preview, error=exc.detail, legs=legs)
