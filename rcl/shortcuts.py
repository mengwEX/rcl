"""Optional shorthand for an exact row of a client-owned, observation-local program menu."""

from collections import Counter
from dataclasses import dataclass, field

from . import macro, projection, references, script, selection, transfer
from .conformance import check_tree
from .language import NAME, RCLError, check_source


@dataclass(frozen=True)
class Choices:
    """Each visible call points to exactly one full invocation and its ordinary transfer script."""

    tool: str
    slots: int
    calls: tuple
    programs: tuple
    expansions: tuple
    tags: bool
    observation: str = field(repr=False)
    definitions: str = field(repr=False)

    def rows(self):
        return [dict(call=call, program=program, bound=bound)
                for call, program, bound in zip(self.calls, self.programs, self.expansions)]

    def bind(self, answer, tree, *, slots, library):
        check_source(answer)
        if (type(slots) is not int or slots != self.slots or self.observation != transfer._encode(tree)
                or self.definitions != transfer._encode(library)):
            raise RCLError("STALE", "Use the original observation, library and slot budget")
        raw = answer.strip()
        if raw not in self.calls:
            raise RCLError("NO_CHOICE", "Copy exactly one offered call with all its displayed arguments")
        index = self.calls.index(raw)
        return index+1, self.programs[index]

    def dispatch(self, answer, tree, slots, request, *, library):
        try:
            index, program = self.bind(answer, tree, slots=slots, library=library)
            if self != offer(tree, self.tool, self.programs, slots=slots, library=library, tags=self.tags):
                raise RCLError("STALE", "The offered programs changed")
        except RCLError as exc:
            return dict(status="rejected", error=exc.detail, preview=None, legs=[])
        result = yield from macro.dispatch(program, tree, slots, request, library=library, tags=self.tags)
        result.update(selected=index, program=program)
        return result


def _arguments(program, tool, tree, library, tags):
    parsed = macro.CALL.fullmatch(program)
    if not parsed or parsed[1] != tool or any(c.isspace() for c in program):
        raise RCLError("SYNTAX", "Expected one complete application without internal whitespace")
    name, *args = parsed[2].split(",")
    form = macro.pattern(library[name])
    points = tree["scene"]["objects"]
    # A literal ID and its unique alias cannot disambiguate different destinations.
    canonical = tuple(references.resolve(arg, "object" if i < len(form.objects) else "target", points, tags)
                      for i, arg in enumerate(args))
    return (name, *args), (name, *canonical)


def offer(tree, tool, programs, *, slots, library, tags=False):
    """Keep at least the pattern and first load. Omit only a forced suffix within this exact offer."""
    check_tree(tree)
    if type(slots) is not int or slots < 1:
        raise RCLError("BUDGET", "A menu needs at least one dispatch slot")
    if type(tool) is not str or not all(NAME.fullmatch(p) for p in tool.split(".")):
        raise RCLError("SYNTAX", "Expected a handling tool path")
    if type(tags) is not bool or not isinstance(library, dict) or not isinstance(programs, (tuple, list)):
        raise RCLError("INPUT", "Expected named patterns, a list of calls and a boolean tag flag")
    if len(programs) > selection.MAX_CHOICES or len(library) > selection.MAX_CHOICES:
        raise RCLError("BUDGET", "Too many choices")
    programs = tuple(programs)
    counts, entries, expanded = Counter(), [], []
    for source in programs:
        check_source(source)
        if source != script.REST and not macro.CALL.fullmatch(source):
            raise RCLError("SYNTAX", "Expected an apply call or a separate wait_remaining()")
        bound = macro.bind(source, tree, library=library, tags=tags)
        tokens, key = ((), ()) if source == script.REST else _arguments(source, tool, tree, library, tags)
        effect = projection.project(bound, tree, slots=slots)
        if effect["projected_m"] is None:
            raise RCLError("CONFLICT", "An offered program has a projected conflict")
        counts.update(key[:i] for i in range(2, len(key)+1))
        entries.append((tokens, key))
        expanded.append(bound)
    calls = []
    for tokens, key in entries:
        if not key:
            if script.REST in calls:
                raise RCLError("AMBIGUOUS", "Wait appears more than once")
            calls.append(script.REST)
            continue
        if counts[key] != 1:
            raise RCLError("AMBIGUOUS", "Duplicate program binding")
        width = next(i for i in range(2, len(key)+1) if counts[key[:i]] == 1)
        calls.append(tool+".choose("+",".join(tokens[:width])+")")
    return Choices(tool, slots, tuple(calls), programs, tuple(expanded), tags, transfer._encode(tree),
                   transfer._encode(library))
