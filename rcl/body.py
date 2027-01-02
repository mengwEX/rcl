"""Bounded Body RCL. Python notation is parsed as data, never executed."""

import ast
import math
import re
from copy import deepcopy

from .language import RCLError

SYNTAX = "body/draft"
MAX_STEPS = 32
MAX_MS = 10000
MAX_WIDTH = 32
NAME = re.compile(r"[a-z][a-z0-9_]*")
GRAMMAR = """Body RCL, one statement per line. Paths and directions are bare dotted names, not strings.
pose(ms, target, ...) starts all targets together. Lines run in order. hold(ms) keeps control.
Targets: to_deg(joint, absolute), by_deg(joint, delta), flex_deg(joint, bend_delta), shift_mm(site, direction, positive_distance), curl_pct(finger, percent).
to_deg and by_deg use signed device angles. flex_deg uses anatomical degrees (+ bends, - extends)
where flexion_sign is advertised. Signs vary by axis and device, never infer from left/right.
Only use writable joints within limits, and advertised sites, directions and curls.
Each joint locks its path. Site locks list the resources it reserves. No two targets may share a lock. Joint deltas start from measured group entry.
x = angle_deg(joint) captures a program-entry angle. Use + and - in numeric expressions. Captured angles are in degrees only.
for _ in range(n): with indented statements repeats 1..8 times. Duration is integer milliseconds.
require_contact(foot) and require_deg(joint, expected, tolerance) check live measurements before continuing.
require_gap_mm(sensor, min, max) checks an advertised signed surface gap at a group boundary. A gap is not a force reading.
At most 32 groups, 32 simultaneous targets and 10000 ms. No imports or other Python operations."""


def compile_body(source, view):
    """Bind literals, paths, units, resources and timing to one advertised snapshot."""
    if not isinstance(source, str) or len(source) > 8192 or not source.isascii() or not source.strip():
        raise RCLError("SYNTAX", "Expected 1..8192 ASCII characters")
    try:
        root = ast.parse(source)
    except (SyntaxError, RecursionError, ValueError) as e:
        raise RCLError("SYNTAX", "Malformed Body program", line=getattr(e, "lineno", 1)) from None
    pending = [(root, 0)]
    count = 0
    while pending:
        node, depth = pending.pop()
        count += 1
        if count > 1024 or depth > 64:
            raise RCLError("BUDGET", "Expression limit exceeded")
        pending.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
    if view["syntax"] != SYNTAX:
        raise RCLError("PROFILE", "Expected " + SYNTAX)
    variables, groups = {}, []
    joints = view["joints"]
    elapsed = 0

    def fail(node, message, code="SYNTAX"):
        raise RCLError(code, message, line=node.lineno)

    def path(node):
        if isinstance(node, ast.Attribute) and NAME.fullmatch(node.attr):
            return path(node.value) + "." + node.attr
        if isinstance(node, ast.Name) and NAME.fullmatch(node.id):
            return node.id
        fail(node, "Expected a bare capability path")

    def call(node):
        if not isinstance(node, ast.Call) or node.keywords or not isinstance(node.func, ast.Name):
            fail(node, "Expected a named Body call with positional arguments")
        return node.func.id, node.args

    def integer(node):
        if not isinstance(node, ast.Constant) or type(node.value) is not int:
            fail(node, "Expected an integer literal")
        return node.value

    def number(node, angles=True):
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            value = node.value
        elif isinstance(node, ast.Name) and node.id in variables and angles:
            value = variables[node.id]
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            value = number(node.operand, angles) * (-1 if isinstance(node.op, ast.USub) else 1)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
            value = number(node.left, angles) + (1 if isinstance(node.op, ast.Add) else -1) * number(
                node.right, angles
            )
        else:
            fail(node, "Expected a number or captured angle with optional + or -")
        if not -1e6 <= value <= 1e6:
            fail(node, "Invalid numeric magnitude", "LIMIT")
        return value

    def joint(node):
        key = path(node)
        if key not in joints:
            fail(node, "Unknown joint " + key, "NO_TARGET")
        return key

    def target(node, ms):
        op, args = call(node)
        if op in ("to_deg", "by_deg", "flex_deg") and len(args) == 2:
            key, value = joint(args[0]), number(args[1])
            cap = joints[key]
            if not cap["writable"]:
                fail(node, key + " is read only: " + cap["reason"], "DISABLED")
            if op == "flex_deg":
                sign = cap.get("flexion_sign")
                if sign not in (-1, 1):
                    fail(node, "No calibrated flexion sign for " + key, "UNSUPPORTED")
                op, value = "by_deg", sign * value
            if op == "to_deg" and not cap["min_deg"] <= value <= cap["max_deg"]:
                fail(node, "Outside joint limits: " + key, "LIMIT")
            if op == "by_deg" and abs(value) > ms * cap["rate_deg_s"] / 1000:
                fail(node, "Requested angle exceeds travel per duration: " + key, "LIMIT")
            return {"op": op, "path": key, "value": value}, cap
        if (op, len(args)) in (("shift_mm", 3), ("curl_pct", 2)):
            key = path(args[0])
            cap = view["sites"].get(key, {}).get(op)
            if not cap:
                fail(node, f"{key} lacks {op}", "UNSUPPORTED")
            value = number(args[-1], angles=False)
            if not cap["min"] <= value <= cap["max"] or not cap["min_ms"] <= ms <= cap["max_ms"]:
                fail(node, "Outside site magnitude or timing limits: " + key, "LIMIT")
            row = {"op": op, "path": key, "value": value}
            if op == "shift_mm":
                direction = path(args[1])
                if direction not in cap["directions"]:
                    fail(node, "Unknown direction for " + key, "UNSUPPORTED")
                row.update(
                    direction=cap["directions"][direction], requested_direction=direction, frame=cap["frame"]
                )
            return row, cap
        fail(node, "Unknown target or wrong arity: " + op)

    def block(stmts, depth=0):
        nonlocal elapsed
        for stmt in stmts:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and not depth:
                name = path(stmt.targets[0])
                op, args = call(stmt.value)
                if "." in name or name in variables or groups or op != "angle_deg" or len(args) != 1:
                    fail(stmt, "Use a unique angle capture before the first statement")
                variables[name] = joints[joint(args[0])]["deg"]
                continue
            if isinstance(stmt, ast.For):
                op, args = call(stmt.iter)
                if (
                    depth >= 2
                    or not isinstance(stmt.target, ast.Name)
                    or stmt.target.id != "_"
                    or stmt.orelse
                    or op != "range"
                    or len(args) != 1
                    or not 1 <= integer(args[0]) <= 8
                ):
                    fail(stmt, "Use for _ in range(1..8) with at most two nesting levels")
                for _ in range(integer(args[0])):
                    block(stmt.body, depth + 1)
                continue
            if not isinstance(stmt, ast.Expr):
                fail(stmt, "Unexpected statement")
            op, args = call(stmt.value)
            if len(groups) >= MAX_STEPS:
                fail(stmt, "Too many groups", "BUDGET")
            group = {"op": op, "line": stmt.lineno}
            if op == "require_contact" and len(args) == 1:
                key = path(args[0])
                if key not in view["contacts"]:
                    fail(stmt, "Unknown contact " + key, "NO_TARGET")
                group.update(path=key)
            elif op == "require_gap_mm" and len(args) == 3:
                key = path(args[0])
                if key not in view.get("gaps_mm", {}):
                    fail(stmt, "Unknown gap sensor " + key, "NO_TARGET")
                group.update(path=key, low=number(args[1], angles=False), high=number(args[2], angles=False))
                if group["low"] > group["high"]:
                    fail(stmt, "Inverted gap interval", "LIMIT")
            elif op == "require_deg" and len(args) == 3:
                group.update(path=joint(args[0]), value=number(args[1]), tolerance=number(args[2]))
                if group["tolerance"] < 0:
                    fail(stmt, "Negative tolerance", "LIMIT")
            elif (op == "hold" and len(args) == 1) or (op == "pose" and 2 <= len(args) <= MAX_WIDTH + 1):
                ms = integer(args[0])
                if ms < view["min_ms"] or ms % view["tick_ms"]:
                    tick = view["tick_ms"]
                    minimum = view["min_ms"]
                    raise RCLError(
                        "TIME_GRID",
                        "Duration below minimum or off tick grid",
                        line=stmt.lineno,
                        requested_ms=ms,
                        min_ms=minimum,
                        tick_ms=tick,
                        next_grid_ms=((max(ms, minimum) + tick - 1) // tick) * tick,
                    )
                elapsed += ms
                if elapsed > min(MAX_MS, view["remaining_ms"]):
                    fail(stmt, "Duration budget exceeded", "BUDGET")
                owners, targets = {}, []
                for arg in args[1:]:
                    action, cap = target(arg, ms)
                    shared = sorted(owners.keys() & set(cap["locks"]))
                    label = {"op": arg.func.id, "path": action["path"], "line": arg.lineno}
                    if shared:
                        raise RCLError(
                            "CONFLICT",
                            "Targets require the same resource",
                            line=arg.lineno,
                            target=label,
                            conflicts=[{"resource": k, "owner": owners[k]} for k in shared],
                        )
                    owners.update(dict.fromkeys(cap["locks"], label))
                    targets.append(action)
                group.update(ms=ms, targets=targets)
            else:
                fail(stmt, "Unknown statement, width or arity: " + op)
            groups.append(group)

    block(root.body)
    if not elapsed:
        raise RCLError("EMPTY", "No timed groups")
    return {"syntax": SYNTAX, "snapshot": view["snapshot"], "planned_ms": elapsed, "groups": groups}


def resolve_angles(group, joints):
    """Recheck a simultaneous group against its actual starting angles."""
    goals = {}
    for item in group["targets"]:
        if item["op"] not in ("to_deg", "by_deg"):
            continue
        key = item["path"]
        cap = joints[key]
        start = cap["deg"]
        goal = item["value"] + (start if item["op"] == "by_deg" else 0)
        if (
            not cap["writable"]
            or not math.isfinite(start)
            or not math.isfinite(goal)
            or not cap["min_deg"] <= goal <= cap["max_deg"]
        ):
            raise RCLError("LIMIT", f"{key} goal {goal:.3f} deg outside permitted range", line=group["line"])
        if abs(goal - start) > group["ms"] * cap["rate_deg_s"] / 1000 + 1e-8:
            raise RCLError("LIMIT", f"{key} exceeds allowed travel per duration", line=group["line"])
        goals[key] = goal
    return goals


def preview_angles(plan, view):
    """Propagate ideal setpoints only. Live checks still precede every group."""
    joints = deepcopy(view["joints"])
    for group in plan["groups"]:
        if "targets" in group:
            for key, value in resolve_angles(group, joints).items():
                joints[key]["deg"] = value
