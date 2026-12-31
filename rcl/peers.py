"""Client-side @same and @other selectors for a caller-defined pair of current nodes."""

import json
import re
from dataclasses import dataclass, field

from .compact import expand
from .conformance import check_tree
from .language import RCLError, check_source, compile_rcl

MAX_CHOICES = 128
CALL = re.compile(r"([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*)\.[a-z][a-z0-9_]*\([^()\r\n/]*\)")
WAIT = re.compile(r"wait_ms\([1-9][0-9]*\)")


def _encode(tree):
    return json.dumps(tree, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _under(target, root):
    return target == root or target.startswith(root + ".")


def _choice(source, roots, tree):
    check_source(source)
    if WAIT.fullmatch(source):
        expand(source, tree)
        return source
    match = CALL.fullmatch(source)
    if not match:
        raise RCLError("SYNTAX", "Offer one compact call on either node or a single wait_ms")
    target = match[1]
    for root, label in zip(roots, ("@same", "@other"), strict=True):
        if _under(target, root):
            steps = compile_rcl(expand(source, tree))["steps"]
            if (len(steps) != 1 or len(steps[0].get("do", [])) != 1
                    or steps[0]["do"][0]["target"] != target):
                raise RCLError("TARGET", "The compact call must act on the named node")
            return label + source[len(root):]
    raise RCLError("TARGET", "The call does not belong to this pair")


@dataclass(frozen=True)
class Offer:
    """Keep this value with the request. The operator only returns a literal choice."""

    same: str
    other: str
    choices: tuple
    observation: str = field(repr=False)

    def describe(self):
        return {"@same": self.same, "@other": self.other, "available": [k for k, _ in self.choices]}

    def bind(self, answer, tree):
        """Resolve a selection to one of the original compact calls without sending it."""
        check_source(answer)
        if self.observation != _encode(tree):
            raise RCLError("STALE", "A peer choice needs its original observation")
        current = offer(tree, self.same, self.other, [value for _, value in self.choices])
        if self != current:
            raise RCLError("STALE", "The peer binding has changed")
        for key, source in self.choices:
            if answer.strip() == key:
                return source
        raise RCLError("NO_CHOICE", "Copy exactly one offered peer choice")


def offer(tree, same, other, calls):
    """The caller supplies an established reference and its unique peer, never a guess from the task."""
    check_tree(tree)
    roles = {n["path"]: n["role"] for n in tree["nodes"]}
    if any(not isinstance(path, str) or path not in roles for path in (same, other)):
        raise RCLError("NO_REFERENCE", "Both peer paths must be present in the current observation")
    if _under(same, other) or _under(other, same):
        raise RCLError("AMBIGUOUS", "Peer subtrees must be disjoint")
    if roles[same] != roles[other]:
        raise RCLError("ROLE", "Peers need the same node role")
    if not isinstance(calls, (list, tuple)) or not 1 <= len(calls) <= MAX_CHOICES:
        raise RCLError("BUDGET", "Offer 1 to 128 compact choices")
    choices = tuple((_choice(call, (same, other), tree), call) for call in calls)
    if len({key for key, _ in choices}) != len(choices):
        raise RCLError("AMBIGUOUS", "Do not offer a choice twice")
    return Offer(same, other, choices, _encode(tree))
