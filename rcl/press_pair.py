"""Short client choices for two named switches, preserving order and the requested hold."""

from dataclasses import dataclass, field

from . import references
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

    def _verify(self, tree):
        self._check(tree)
        if self != offer(tree, [source for _, source in self.choices]):
            raise RCLError("STALE", "Changed switch bindings")

    def templates(self, tree, *, reverse=False):
        """Display the same choices using one field for a complete ordered pair."""
        self._verify(tree)
        return _templates(self.choices, reverse)

    def timing(self, tree):
        """Choose the hold or an explicit wait before choosing a pair."""
        self._verify(tree)
        return PressTiming(self)

    def tagged(self, tree, tags):
        """Give each offered switch exactly one unambiguous, observed target tag."""
        self._verify(tree)
        if not isinstance(tags, (list, tuple)) or not 1 <= len(tags) <= 2*len(self.choices):
            raise RCLError("ARITY", "Supply one observed target tag for each offered switch")
        matches = references.tag_status(tree, "target", tags)
        if len(matches) != len(tags):
            raise RCLError("AMBIGUOUS", "Duplicate switch tag")
        names = {}
        for tag, result in matches.items():
            if result["status"] != "UNIQUE":
                raise RCLError(result["status"], "A switch tag must identify one observed target")
            if result["target"] in names:
                raise RCLError("AMBIGUOUS", "A switch may have only one offered spelling")
            names[result["target"]] = tag
        rows, used = [], set()
        for label, source in self.choices:
            if WAIT.fullmatch(label):
                rows.append((label, source))
                continue
            form, args = label[:-1].split("(")
            first, second, hold = args.split(",")
            if first not in names or second not in names:
                raise RCLError("NO_REFERENCE", "Missing a tag for an offered switch")
            used.update((first, second))
            rows.append((f"{form}({names[first]},{names[second]},{hold})", source))
        if set(names) != used:
            raise RCLError("NO_CHOICE", "Unexpected target outside the offer")
        return TaggedPressMenu(self, tuple(tags), tuple(rows))

    def bind(self, answer, tree, *, literal=False):
        """Accept one form only. For a parallel pair, member order has no effect."""
        check_source(answer)
        self._verify(tree)
        if type(literal) is not bool:
            raise RCLError("INPUT", "Choose one switch menu format")
        selected = answer.strip(" \r\n\t")
        for label, source in self.choices:
            if selected == (source if literal else label):
                return source
            if label.startswith("together("):
                _, _, reverse, reversed_source = _entry(source, tree, {})
                if selected == (reversed_source if literal else reverse):
                    return source
        raise RCLError("NO_CHOICE", "Select one offered program without changing the switches, order or timing")


@dataclass(frozen=True)
class TaggedPressMenu:
    """Client spelling only. The driver always receives the original compact program."""

    menu: PressMenu
    tags: tuple
    choices: tuple

    def _verify(self, tree):
        if self.menu.tagged(tree, self.tags) != self:
            raise RCLError("STALE", "Changed tagged switch bindings")

    def templates(self, tree, *, reverse=False):
        """Keep the tag pair indivisible. Only equal hold sets may be combined."""
        self._verify(tree)
        return _templates(self.choices, reverse)

    def timing(self, tree):
        self._verify(tree)
        return PressTiming(self)

    def bind(self, answer, tree):
        check_source(answer)
        self._verify(tree)
        candidate = answer.strip(" \r\n\t")
        for label, source in self.choices:
            if candidate == label:
                return source
            if label.startswith("together("):
                first, second, ms = label[9:-1].split(",")
                if candidate == f"together({second},{first},{ms})":
                    return source
        raise RCLError("NO_CHOICE", "Use one offered tag pair and hold or a listed wait")


@dataclass(frozen=True)
class PressTiming:
    """A read-only view. Only a complete choice can produce a compact line."""

    menu: PressMenu | TaggedPressMenu

    def _rows(self, tree):
        self.menu._verify(tree)
        rows = {}
        for label, source in self.menu.choices:
            if WAIT.fullmatch(label):
                rows[label] = {None: source}
            else:
                prefix, ms = label[:-1].rsplit(",", 1)
                rows.setdefault(f"hold_ms({ms})", {})[prefix + ")"] = source
        return rows

    def durations(self, tree, *, reverse=False):
        """Each distinct hold or wait in order of first appearance."""
        return _ordered(self._rows(tree), reverse)

    def _options(self, duration, tree):
        check_source(duration)
        options = self._rows(tree).get(duration.strip(" \r\n\t"))
        if options is None:
            raise RCLError("NO_CHOICE", "Use one offered hold or wait")
        return options

    def pairs(self, duration, tree, *, reverse=False):
        """List only the pairs offered at this hold. A wait has no second choice."""
        options = self._options(duration, tree)
        return _ordered([] if None in options else options, reverse)

    def bind(self, duration, pair, tree):
        """Require None for a wait. Accept either member order for a parallel pair."""
        options = self._options(duration, tree)
        if pair is None and None in options:
            return options[None]
        if pair is not None and None not in options:
            check_source(pair)
            candidate = pair.strip(" \r\n\t")
            for label, source in options.items():
                if candidate == label:
                    return source
                if label.startswith("together("):
                    first, second = label[9:-1].split(",")
                    if candidate == f"together({second},{first})":
                        return source
        raise RCLError("NO_CHOICE", "Use a pair offered at this hold, or no pair for a wait")


def _ordered(items, reverse):
    if type(reverse) is not bool:
        raise RCLError("INPUT", "Expected a boolean order flag")
    return list(reversed(items) if reverse else items)


def _templates(choices, reverse):
    """Factor out common hold sets without adding crossed pairs, orders or times."""
    if type(reverse) is not bool:
        raise RCLError("INPUT", "Expected a boolean order flag")
    by_pair = {}
    for label, _ in choices:
        if WAIT.fullmatch(label):
            by_pair[label, None] = []
        else:
            verb, args = label[:-1].split("(")
            pair, ms = args.rsplit(",", 1)
            by_pair.setdefault((verb, pair), []).append(int(ms))
    groups = {}
    for (verb, pair), holds in by_pair.items():
        groups.setdefault((verb, tuple(sorted(holds))), []).append(pair)
    rows = []
    for (verb, holds), pairs in groups.items():
        if not holds:
            rows.append({"template": verb, "fields": {}})
            continue
        fields = {"pair": pairs, "hold_ms": list(holds)}
        if reverse:
            for values in fields.values():
                values.reverse()
        rows.append({"template": verb + "({pair},{hold_ms})", "fields": fields})
    return rows[::-1] if reverse else rows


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
