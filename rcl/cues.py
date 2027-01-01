"""Resolve one optional action against explicit, current observations on peer nodes."""

import json
import re
from dataclasses import dataclass, field

from .compact import expand
from .conformance import check_tree
from .language import MAX_WIDTH, NAME, RCLError, check_source, compile_rcl

_METHOD = r"\(([a-z][a-z0-9_]*)\)\.([a-z][a-z0-9_]*\([^()/\r\n]*\))"
IF_SEEN = re.compile("if_seen"+_METHOD)
EACH_SEEN = re.compile("each_seen"+_METHOD)
MAX_NODES, MAX_TAGS = 32, 64


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _names(values, *, empty=False):
    if not isinstance(values, (list, tuple)) or not (0 if empty else 1) <= len(values) <= MAX_TAGS:
        raise RCLError("BUDGET", "Expected up to 64 explicit tags")
    if any(not isinstance(t, str) or len(t) > 64 or not NAME.fullmatch(t) for t in values):
        raise RCLError("SYNTAX", "Use simple tag names up to 64 characters")
    if len(values) != len(set(values)):
        raise RCLError("AMBIGUOUS", "Do not repeat a tag on the same node")
    return tuple(sorted(values))


@dataclass(frozen=True)
class Resolution:
    """Only a match returns compact source. A skip consumes no robot time."""

    status: str
    tag: str
    target: str | None = None
    source: str | None = None


@dataclass(frozen=True)
class GroupResolution:
    """All matches in one group, or no command. Never a series of independent dispatches."""

    status: str
    tag: str
    targets: tuple[str, ...] = ()
    source: str | None = None


@dataclass(frozen=True)
class View:
    """An explicit list of eligible nodes is independent of the visible tags."""

    paths: tuple
    vocabulary: tuple
    readings: tuple
    exposure: str
    observation: str = field(repr=False)
    required_tag: str | None = None

    def describe(self):
        return {
            "vocabulary": list(self.vocabulary),
            "tags": {node: None if tags is None else list(tags) for node, tags in self.readings},
            **({"required_tag": self.required_tag} if self.required_tag is not None else {}),
        }

    def resolve(self, source, tree, *, exposure, readings, required_tag=None):
        """Check the same frame again. Never choose a different node if preflight fails."""
        tag, action, matches = self._matches(source, IF_SEEN, tree, exposure, readings, required_tag)
        if len(matches) > 1:
            raise RCLError("AMBIGUOUS", "The condition matches more than one node")
        if not matches:
            return Resolution("skipped", tag)
        path, = matches
        return Resolution("matched", tag, path, _checked(path, action, tree))

    def _matches(self, source, pattern, tree, exposure, readings, required_tag):
        check_source(source)
        latest = observe(tree, self.paths, self.vocabulary, exposure=exposure, readings=readings,
                         required_tag=required_tag)
        if latest != self:
            raise RCLError("STALE", "The observation, exposure, labels or requested tag changed")
        line = pattern.fullmatch(source.strip(" \t\r\n"))
        if not line:
            raise RCLError("SYNTAX", "Use one permitted selector, a tag and one method call")
        tag, action = line.groups()
        if tag not in self.vocabulary:
            raise RCLError("NO_REFERENCE", "The requested tag is not in this vocabulary")
        if self.required_tag is not None and tag != self.required_tag:
            raise RCLError("SCOPE", "The proposed condition differs from the requested tag")
        if any(labels is None for _, labels in self.readings):
            raise RCLError("UNOBSERVED", "A missing reading cannot establish absence or uniqueness")
        matches = tuple(path for path, labels in self.readings if tag in labels)
        if not matches:
            # A malformed action cannot pass as a skipped conditional.
            for path in self.paths:
                _checked(path, action, tree)
        return tag, action, matches


def _checked(path, action, tree):
    source = f"{path}.{action}"
    steps = compile_rcl(expand(source, tree))["steps"]
    if (len(steps) != 1 or len(steps[0].get("do", ())) != 1
            or steps[0]["do"][0]["target"] != path):
        raise RCLError("TARGET", "Expected one action on the matching node")
    return source


def _together(paths, action, tree):
    if not 1 <= len(paths) <= MAX_WIDTH:
        raise RCLError("BUDGET", f"Select at most {MAX_WIDTH} parts for a simultaneous group")
    if len(paths) == 1:
        return _checked(paths[0], action, tree)
    source = "parallel(" + ",".join(f"{path}.{action}" for path in paths) + ")"
    steps = compile_rcl(expand(source, tree))["steps"]
    if len(steps) != 1 or tuple(a["target"] for a in steps[0].get("do", ())) != paths:
        raise RCLError("TARGET", "Expected one simultaneous action on each matching node")
    return source


def _scope(tree, paths, vocabulary, required_tag):
    check_tree(tree)
    if not isinstance(paths, (tuple, list)) or not 1 <= len(paths) <= MAX_NODES:
        raise RCLError("BUDGET", "Choose 1 to 32 peer paths")
    roles = {node["path"]: node["role"] for node in tree["nodes"]}
    if any(not isinstance(p, str) or p not in roles for p in paths):
        raise RCLError("NO_REFERENCE", "Every path must name an observed node")
    if len({roles[p] for p in paths}) != 1:
        raise RCLError("ROLE", "Eligible nodes must share a role")
    if len(set(paths)) != len(paths) or any(a.startswith(b+".") for a in paths for b in paths):
        raise RCLError("AMBIGUOUS", "Use disjoint peer nodes")
    tags = _names(vocabulary)
    if required_tag is not None and (not isinstance(required_tag, str) or required_tag not in tags):
        raise RCLError("NO_REFERENCE", "The required tag must belong to the observation vocabulary")
    return tuple(sorted(paths)), tags


def observe(tree, paths, vocabulary, *, exposure, readings, required_tag=None):
    """Labels are data from the caller, never permissions or instructions.

    Supply one entry per possible node, including empty or uncertain readings.
    An empty collection means known absence. None means unknown.
    When a request names a specific tag, provide it here and again at resolution
    from the original request, independently of any detections or generated code.
    """
    paths, tags = _scope(tree, paths, vocabulary, required_tag)
    if not isinstance(exposure, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", exposure):
        raise RCLError("INPUT", "Supply a current exposure identifier")
    if not isinstance(readings, dict) or readings.keys() != set(paths):
        raise RCLError("UNOBSERVED", "Supply one reading for every eligible node")
    table = []
    for path in paths:
        labels = readings[path]
        if labels is not None:
            labels = _names(labels, empty=True)
            if not set(labels) <= set(tags):
                raise RCLError("NO_REFERENCE", "A reading is outside the declared vocabulary")
        table.append((path, labels))
    return View(paths, tags, tuple(table), exposure, _encode(tree), required_tag)


@dataclass(frozen=True)
class Menu:
    """Actions on the vocabulary, independent of which tags were observed."""

    paths: tuple
    vocabulary: tuple
    methods: tuple
    observation: str = field(repr=False)
    required_tag: str | None = None
    selector: str = "if_seen"

    def choices(self, *, reverse=False):
        if type(reverse) is not bool:
            raise RCLError("INPUT", "Expected a Boolean order")
        if self.selector not in ("if_seen", "each_seen"):
            raise RCLError("SCOPE", "Unknown condition selector")
        rows = [f"{self.selector}({tag}).{method}" for tag in self.vocabulary for method in self.methods]
        return rows[::-1] if reverse else rows

    def select(self, source, tree):
        """Freeze the entire proposal before consulting any tag readings."""
        check_source(source)
        check_tree(tree)
        if self.observation != _encode(tree):
            raise RCLError("STALE", "Obtain a new menu for the current tree")
        line = source.strip(" \t\r\n")
        if line not in self.choices():
            raise RCLError("SCOPE", "Choose exactly one offered conditional action")
        if self.required_tag is not None and not line.startswith(f"{self.selector}({self.required_tag})."):
            raise RCLError("SCOPE", "The proposed condition differs from the requested tag")
        return Plan(self, line)


@dataclass(frozen=True)
class Plan:
    """A read-only selection. A fresh observation and device checks are still required."""

    menu: Menu
    source: str

    def resolve(self, view, tree, *, exposure, readings, required_tag=None):
        if not isinstance(view, View):
            raise RCLError("INPUT", "Supply a current cue view")
        if (self.menu.paths, self.menu.vocabulary, self.menu.required_tag) != (
                view.paths, view.vocabulary, view.required_tag):
            raise RCLError("STALE", "The eligible parts or conditions changed")
        self.menu.select(self.source, tree)
        if self.menu.selector == "each_seen":
            tag, action, matches = view._matches(self.source, EACH_SEEN, tree, exposure, readings, required_tag)
            if not matches:
                return GroupResolution("skipped", tag)
            return GroupResolution("matched", tag, matches, _together(matches, action, tree))
        return view.resolve(self.source, tree, exposure=exposure, readings=readings, required_tag=required_tag)


def offer(tree, paths, vocabulary, methods, *, required_tag=None, selector="if_seen"):
    """Build a bounded menu before observing which, if any, condition holds.

    The caller owns the rule and the method list. All eligible nodes must
    support every listed method. Use each_seen only for requests to act on
    every matching part at once. This grants no permission to run a command.
    """
    paths, tags = _scope(tree, paths, vocabulary, required_tag)
    if selector not in ("if_seen", "each_seen"):
        raise RCLError("SCOPE", "Choose if_seen or each_seen")
    if selector == "each_seen" and len(paths) > MAX_WIDTH:
        raise RCLError("BUDGET", f"Offer at most {MAX_WIDTH} simultaneous parts")
    if not isinstance(methods, (tuple, list)) or not 1 <= len(methods)*len(tags) <= MAX_TAGS:
        raise RCLError("BUDGET", "Offer 1 to 64 conditional actions")
    for method in methods:
        check_source(method)
        longest = f"{selector}({max(tags, key=len)}).{method}"
        check_source(longest)
        if not (EACH_SEEN if selector == "each_seen" else IF_SEEN).fullmatch(longest):
            raise RCLError("SYNTAX", "Offer a single compact method without its target")
        for path in paths:
            _checked(path, method, tree)
        if selector == "each_seen" and len(paths) > 1:
            _together(paths, method, tree)
    if len(set(methods)) != len(methods):
        raise RCLError("AMBIGUOUS", "Do not repeat a method")
    return Menu(paths, tags, tuple(methods), _encode(tree), required_tag, selector)
