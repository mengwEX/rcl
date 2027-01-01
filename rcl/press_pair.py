"""Short client choices for two named switches, preserving order and the requested hold."""

from dataclasses import dataclass, field

from .checker import validate
from .compact import COMPACT, expand
from .conformance import check_tree
from .language import RCLError, check_source, compile_rcl
from .peers import MAX_CHOICES, WAIT, _encode


def _entry(source, tree, tools):
    check_source(source)
    program = compile_rcl(expand(source, tree))
    if WAIT.fullmatch(source):
        return source, source, None, None
    groups = program["steps"]
    if [len(g.get("do", [])) for g in groups] not in ([2], [1, 1]):
        raise RCLError("ARITY", "Offer exactly two presses or one explicit wait")
    actions = [a for g in groups for a in g["do"]]
    if (any(a["op"] != "press" for a in actions) or actions[0]["hold_ms"] != actions[1]["hold_ms"]
            or actions[0]["target"] == actions[1]["target"] or actions[0]["ref"] == actions[1]["ref"]):
        raise RCLError("CONFLICT", "Use distinct tools and switches and the same hold time")
    for action in actions:
        if tools.setdefault(action["ref"], action["target"]) != action["target"]:
            raise RCLError("CONFLICT", "A switch must name one tool throughout this menu")
    hold = actions[0]["hold_ms"]
    first, second = (a["ref"] for a in actions)
    a, b = (f'{item["target"]}.press_ms({item["ref"]},{hold})' for item in actions)
    if len(groups) == 2:
        return f"then({first},{second},{hold})", f"{a}.{b}", None, None
    return (f"together({first},{second},{hold})", f"parallel({a},{b})",
            f"together({second},{first},{hold})", f"parallel({b},{a})")


@dataclass(frozen=True)
class PressMenu:
    choices: tuple
    observation: str = field(repr=False)

    def _check(self, tree):
        if self.observation != _encode(tree):
            raise RCLError("STALE", "The switch menu belongs to a different observation")

    def preflight(self, host):
        """Require the device to confirm every program before displaying this menu."""
        tree = host.observe()
        self._check(tree)
        for _, source in self.choices:
            canonical = expand(source, tree)
            ms = validate(compile_rcl(canonical), tree)
            result = host.check(tree["snapshot"], source, syntax=COMPACT)
            if (not isinstance(result, dict) or result.get("status") != "valid"
                    or result.get("canonical") != canonical or type(result.get("planned_ms")) is not int
                    or result["planned_ms"] != ms):
                raise RCLError("PRECONDITION", "The device did not confirm every proposed switch program")
        self._check(host.observe())

    def bind(self, answer, tree, *, literal=False):
        """Accept one form only. For a parallel pair, member order has no effect."""
        check_source(answer)
        self._check(tree)
        if type(literal) is not bool:
            raise RCLError("INPUT", "Choose one switch menu format")
        selected = answer.strip(" \r\n\t")
        current = offer(tree, [source for _, source in self.choices])
        if self != current:
            raise RCLError("STALE", "Changed switch bindings")
        for label, source in current.choices:
            if selected == (source if literal else label):
                return source
            if label.startswith("together("):
                _, _, reverse, reversed_source = _entry(source, tree, {})
                if selected == (reversed_source if literal else reverse):
                    return source
        raise RCLError("NO_CHOICE", "Select one offered program without changing the switches, order or timing")


def offer(tree, sources):
    """Build from caller-supplied canonical compact lines. This grants no permission to move."""
    check_tree(tree)
    if not isinstance(sources, (list, tuple)) or not 1 <= len(sources) <= MAX_CHOICES:
        raise RCLError("ARITY", "Expected a bounded list of switch programs")
    tools, choices, used = {}, [], set()
    for source in sources:
        label, exact, reverse, _ = _entry(source, tree, tools)
        if exact != source:
            raise RCLError("SYNTAX", "Use one compact line per choice, with a dot for serial presses")
        if label in used:
            raise RCLError("CONFLICT", "Duplicate switch choice")
        used.add(label)
        if reverse:
            used.add(reverse)
        choices.append((label, source))
    return PressMenu(tuple(choices), _encode(tree))
