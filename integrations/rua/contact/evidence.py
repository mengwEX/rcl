"""Common evidence checks for unedited RUA requests and simulation receipts."""

import hashlib
import math
from collections import Counter

from rcl.compact import COMPACT
from rcl.conformance import check_tree
from rcl.session import Session

from ..operator import BUDGET
from ..report import HERE, require
from ..rsi import fingerprint
from .inference import checkpoint, rgb_digest

ROOT = HERE/"contact"


def verify_turn(t, i, user, sim=None, camera=None, preflight=None, *, bind=None):
    tree = t["tree"]
    check_tree(tree)
    require(t["user_sha256"] == hashlib.sha256(user.encode()).hexdigest(), "Model input changed")
    require(len(bytes.fromhex(t["rgb"])) == 32, "Invalid image digest")
    generation = t["generation"]
    require(0 < generation["output_tokens"] <= BUDGET and generation["input_tokens"] > 0
            and math.isfinite(generation["seconds"]) and generation["seconds"] >= 0, "Invalid model response")
    if sim is None:
        host = Session()
        host._bind(tree)
        if preflight:
            host._preflight = lambda program, ms: preflight(tree, program)
    else:
        host = sim
        require(dict(host.observe(), snapshot=tree["snapshot"]) == tree, "Observed state changed")
        if camera:
            require(rgb_digest(camera()) == t["rgb"], "Camera drift")
    snap, raw = host.observe()["snapshot"], generation["raw"]
    rejection = None
    if bind:
        raw, rejection, binding = bind(tree, raw)
        require({k: t[k] for k in ("bound", "form") if k in t} == binding, "Form binding changed")
    check = rejection or host.check(snap, raw, syntax=COMPACT, preview=True)
    require(check == t["check"], "Source or preflight drift")
    require(("receipt" in t) == (check["status"] == "valid"), "Wrong dispatch")
    if "receipt" not in t:
        return tree["snapshot"], tree["scene"]["tick"]
    r = t["receipt"]
    require(r["before"] == tree["snapshot"] and r["before"] != r["after"] and
            r["request_id"] == f"rua-{i}" and 0 < r["elapsed_ms"] <= check["planned_ms"] and
            r["status"] in ("succeeded", "failed", "interrupted"), "Dispatch mismatch")
    if sim is not None:
        actual = sim.run(r["request_id"], snap, raw, syntax=COMPACT)
        require(actual["before"] == snap and actual["after"] == sim.observe()["snapshot"]
                and dict(actual, before=r["before"], after=r["after"]) == r, "Measured effect changed")
    return r["after"], tree["scene"]["tick"] + r["elapsed_ms"]//tree["scene"]["tick_ms"]


def audit_turns(row, role, limit, build, feedback, early, sim=None, camera=None, preflight=None):
    require(row["operator"] == checkpoint() and row["system"] == fingerprint(role), "Operator drift")
    turns, history = row["turns"], []
    require(1 <= len(turns) <= limit, "Wrong batch count")
    snapshot = turns[0]["tree"]["snapshot"]
    tick = 0
    for i, t in enumerate(turns):
        tree = t["tree"]
        require(tree["snapshot"] == snapshot and tree["scene"]["tick"] == tick and
                tree["scene"]["remaining_ms"] > 0 and not early(history), "Session gap or extra request")
        user = build(tree, history)
        snapshot, tick = verify_turn(t, i, user, sim, camera, preflight)
        history.append(feedback(t["generation"]["raw"], t.get("receipt", t["check"])))
        after = turns[i+1]["tree"] if i+1 < len(turns) else row["end"]
        if "receipt" not in t:
            require(after == tree, "State changed on rejection")
    end = row["end"]
    check_tree(end)
    require(end["snapshot"] == snapshot and end["scene"]["tick"] == tick, "Missing final state")
    require(len(turns) == limit or not end["scene"]["remaining_ms"] or early(history), "Stopped early")
    if sim is not None:
        require(dict(sim.observe(), snapshot=snapshot) == end, "Final state changed")


def usage(rows):
    turns = [t for r in rows for t in r["turns"]]
    return dict(calls=len(turns), valid=sum("receipt" in t for t in turns),
                errors=dict(Counter(t["check"]["error"]["code"] for t in turns if "receipt" not in t)),
                **{k: sum(t["generation"][k] for t in turns) for k in ("input_tokens", "output_tokens")})


def paired(rows, lhs, rhs, passed):
    require([r["seed"] for r in rows[lhs]] == [r["seed"] for r in rows[rhs]], "Missing pairs")
    a, b = ({r["seed"] for r in rows[k] if passed(r["outcome"])} for k in (lhs, rhs))
    up, down = b-a, a-b
    n = len(up)+len(down)
    exact = min(1., 2*sum(math.comb(n, i) for i in range(min(len(up), len(down))+1))/2**n)
    return dict(start=lhs, candidate=rhs, gained=sorted(up), lost=sorted(down), sign_test=exact)
