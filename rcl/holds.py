"""A client may request an exact number of numbered hold times for one advertised switch."""

import re
from dataclasses import dataclass, field

from .compact import catalog
from .conformance import check_tree
from .language import MAX_MS, RCLError, check_source
from .transfer import _encode

DECIMAL = re.compile(r"[1-9][0-9]{0,4}")


@dataclass(frozen=True)
class HoldForm:
    path: str
    target: str
    count: int
    choices: tuple
    overhead_ms: int
    observation: str = field(repr=False)

    def public(self):
        return dict(call=self.path, switch=self.target, positions=list(range(1, self.count+1)),
                    durations_ms=list(self.choices))

    def bind(self, answer, tree):
        check_source(answer)
        if self.observation != _encode(tree) or self != offer(tree, self.path, self.target, self.count):
            raise RCLError("STALE", "The switch form is for a different observation")
        fields = re.split(r"[ \t\r\n]+", answer.strip(" \t\r\n"))
        if len(fields) != 2*self.count:
            raise RCLError("ARITY", "Supply one position and hold time for every field")
        durations = []
        for i, (number, value) in enumerate(zip(fields[::2], fields[1::2]), 1):
            if number != str(i) or not DECIMAL.fullmatch(value):
                raise RCLError("SYNTAX", "Use ascending positions and bare integer milliseconds")
            if int(value) not in self.choices:
                raise RCLError("LIMIT", "Hold duration was not offered")
            durations.append(int(value))
        total = self.count*self.overhead_ms+sum(durations)
        remaining = tree["scene"]["remaining_ms"]
        if total > MAX_MS or (remaining is not None and total > remaining):
            raise RCLError("BUDGET", "Press series exceeds the available time")
        return f"{self.path}({self.target},"+",".join(fields[1::2])+")"


def offer(tree, path, target, count):
    """A form supplies no answer. Its client must still check the bound compact source with the host."""
    check_tree(tree)
    calls = catalog(tree)["calls"]
    if not isinstance(path, str) or path not in calls or calls[path]["op"] != "press":
        raise RCLError("UNSUPPORTED", "A hold form requires an available press operation")
    cap = calls[path]
    if not isinstance(target, str) or target not in cap["refs"]:
        raise RCLError("NO_REFERENCE", "Expected a registered switch on this tool")
    node = next(n for n in tree["nodes"] if n["path"] == path.rsplit(".", 1)[0])
    if node["state"]["switches"][target]:
        raise RCLError("DISABLED", "Switch is already active")
    if type(count) is not int or not 1 <= count <= cap.get("max_presses", 1):
        raise RCLError("ARITY", "The switch does not support this number of holds")
    overhead, choices = cap["overhead_ms"], tuple(cap["holds_ms"])
    remaining = tree["scene"]["remaining_ms"]
    if remaining is not None and count*(overhead+min(choices)) > remaining:
        raise RCLError("BUDGET", "The shortest series exceeds the remaining clock")
    return HoldForm(path, target, count, choices, overhead, _encode(tree))
