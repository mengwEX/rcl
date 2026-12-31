"""Resolve explicit role-scoped tags and vertical anchor relations in client transfer plans."""

import re

from . import script
from .conformance import check_tree
from .language import NAME, RCLError, check_source

MOVE = re.compile(r"([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*)\.transfer\(([^\r\n]*)\)")
ON = re.compile(r"on\((@?[a-z][a-z0-9_]*)\)")


def vertical(obj):
    """An on() point follows the named load at a strictly positive world-Z offset."""
    a = obj.get("anchor")
    if a and a["offset_m"][:2] == [0, 0] and a["offset_m"][2] > 0:
        return a["object"]


def unique(token, candidates):
    if not candidates:
        raise RCLError("NO_REFERENCE", f"No matching point for {token}")
    if len(candidates) != 1:
        raise RCLError("AMBIGUOUS", f"Several points match {token}")
    return candidates[0]


def _matches(tree, role):
    check_tree(tree)
    if role not in ("object", "target"):
        raise ValueError("Expected object or target")
    if "scene" not in tree:
        raise RCLError("UNSUPPORTED", "Tag lookup needs a measured scene")
    matches = {}
    for name, point in tree["scene"]["objects"].items():
        if point["role"] == role:
            for tag in point.get("tags", []):
                matches.setdefault("@"+tag, []).append(name)
    return matches


def selectors(tree, role):
    """Return only the role's unambiguous tag spellings, in lexical order and independent of task."""
    matches = _matches(tree, role)
    return {key: names[0] for key, names in sorted(matches.items()) if len(names) == 1}


def tag_status(tree, role, tokens):
    """Explain the requested @tags in this observation. Only unique matches expose an ID."""
    matches = _matches(tree, role)
    if not isinstance(tokens, (list, tuple)):
        raise ValueError("Expected a list or tuple of @tags")
    out = {}
    for token in tokens:
        if not isinstance(token, str) or not token.startswith("@") or not NAME.fullmatch(token[1:]):
            raise RCLError("SYNTAX", "Expected an @tag")
        names = matches.get(token, ())
        if len(names) == 1:
            out[token] = {"status": "UNIQUE", role: names[0]}
        else:
            out[token] = {"status": "AMBIGUOUS" if names else "NO_REFERENCE"}
    return out


def resolve(token, role, points, tags):
    """Always require exactly one match. Never choose by distance, task or iteration order."""
    if NAME.fullmatch(token):
        if token not in points:
            raise RCLError("NO_REFERENCE", f"Unknown point {token}")
        if points[token]["role"] != role:
            raise RCLError("ROLE", f"Expected a {role} ID")
        return token
    if tags and token.startswith("@") and NAME.fullmatch(token[1:]):
        return unique(token, [name for name, obj in points.items()
                              if obj["role"] == role and token[1:] in obj.get("tags", ())])
    match = ON.fullmatch(token)
    if match and role == "target":
        parent = resolve(match[1], "object", points, tags)
        return unique(token, [k for k, obj in points.items() if vertical(obj) == parent])
    raise RCLError("SYNTAX", f"Invalid {role} reference")


def bind(source, tree, *, tags=False):
    """Literal IDs in the returned script are fixed. The dispatcher still remeasures each stage."""
    check_source(source)
    check_tree(tree)
    if "scene" not in tree:
        raise RCLError("UNSUPPORTED", "Handling references need a measured scene")
    lines = []
    for raw in source.strip().split("\n"):
        line = raw.strip()
        if "@" in line or re.search(r"(?<![a-z0-9_])on\(", line):
            call = MOVE.fullmatch(line)
            if not call:
                raise RCLError("SYNTAX", "Selectors are available in transfer arguments only")
            args = call[2].split(",")
            if len(args) % 2:
                raise RCLError("ARITY", "Expected object,target pairs")
            names = [resolve(arg.strip(), ("object", "target")[i % 2], tree["scene"]["objects"], tags)
                     for i, arg in enumerate(args)]
            line = f"{call[1]}.transfer({','.join(names)})"
        lines.append(line)
    return "\n".join(lines)


def dispatch(source, tree, slots, request, *, tags=False):
    try:
        bound = bind(source, tree, tags=tags)
    except RCLError as exc:
        return dict(status="rejected", error=exc.detail, preview=None, legs=[])
    result = yield from script.dispatch(bound, tree, slots, request)
    result["bound"] = bound
    return result
