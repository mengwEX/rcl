"""A client form for repeating an absolute gripper target during one arm's tool moves."""

from dataclasses import dataclass, field

from .checker import _conflict
from .compact import NUMBER, _Compact, catalog, expand
from .conformance import check_tree
from .dual import SIDES
from .language import MAX_ITEMS, MAX_MS, RCLError, check_source, compile_rcl
from .profiles import DUAL_PROFILE
from .transfer import _encode


@dataclass(frozen=True)
class Grip:
    side: str
    percent: tuple
    tools: tuple
    observation: str = field(repr=False)

    def public(self):
        return dict(signature="with_curl_pct(percent,tool_chain)", gripper=self.side+".gripper",
                    percent=list(self.percent), calls=[
                        dict(signature=signature, default_ms=default, min_ms=low, max_ms=high)
                        for signature, default, low, high in self.tools])

    def bind(self, source, tree):
        """Return checked compact source. A driver must preflight it before motion."""
        check_source(source)
        if self.observation != _encode(tree) or self != offer(tree, self.side):
            raise RCLError("STALE", "Request a new grip form for this observation")
        parser = _Compact(source, tree)
        parser.take("with_curl_pct")
        parser.take("(")
        value = parser.take()
        if not NUMBER.fullmatch(value):
            parser.fail("Use a bare decimal closure percentage", "UNIT")
        parser.take(",")
        groups = []
        while True:
            if len(groups) >= MAX_ITEMS//2:
                parser.fail("Each coordinated step uses two actions", "BUDGET")
            start = parser.start
            action = parser.command()
            command = source[start:parser.previous_end]
            steps = compile_rcl(f'rcl("{DUAL_PROFILE}").{action}')["steps"]
            if len(steps) != 1 or len(steps[0].get("do", [])) != 1 or parser.solo:
                parser.fail("Use one tool move per step", "CONFLICT")
            move = steps[0]["do"][0]
            if move["target"] != self.side+".tool" or move["op"] not in ("reach", "move", "rotate", "pose"):
                parser.fail("Use only the selected arm's tool", "CONFLICT")
            curl = f'{self.side}.gripper.curl_pct({value},{move["ms"]}ms)'
            groups.append(f"parallel({command},{curl})")
            if parser.token == ")":
                break
            parser.take(".")
        parser.take(")")
        if parser.token:
            parser.fail("The grip form occupies one batch", "BATCH")
        result = ".".join(groups)
        expand(result, tree)
        return result


def offer(tree, side):
    """Advertise a coordinated setpoint only when an arm has independent resources."""
    check_tree(tree)
    if tree["profile"] != DUAL_PROFILE or side not in SIDES:
        raise RCLError("UNSUPPORTED", "Select one arm on the dual-arm profile")
    nodes = {node["path"]: node for node in tree["nodes"]}
    tool = nodes.get(side+".tool")
    grip = nodes.get(side+".gripper")
    if not tool or tool["role"] != "tool" or not grip or grip["role"] != "gripper":
        raise RCLError("UNSUPPORTED", "Expected sibling tool and gripper nodes")
    cap = grip["actions"].get("curl")
    if not cap or not cap["enabled"]:
        raise RCLError("UNSUPPORTED", "No available closure target")
    tick = tree["scene"]["tick_ms"]
    remaining = tree["scene"]["remaining_ms"]
    limit = MAX_MS if remaining is None else min(MAX_MS, remaining)
    tools = []
    for name, call in catalog(tree)["calls"].items():
        if not name.startswith(side+".tool.") or call["op"] not in ("reach", "move", "rotate", "pose"):
            continue
        if "id" in call["args"] and not tree["scene"]["objects"]:
            continue
        motion = tool["actions"][call["op"]]
        if any(_conflict(a, b) for a in motion["locks"] for b in cap["locks"]):
            continue
        low = (max(cap["min_ms"], motion["min_ms"])+tick-1)//tick*tick
        high = min(limit, cap["max_ms"], motion["max_ms"])//tick*tick
        if low <= high:
            default = call["ms"] if low <= call["ms"] <= high else None
            tools.append((call["signature"], default, low, high))
    if not tools:
        raise RCLError("UNSUPPORTED", "No independent tool and curl pair fits the available clock")
    return Grip(side, (100*cap["min_fraction"], 100*cap["max_fraction"]), tuple(tools), _encode(tree))
