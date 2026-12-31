"""Two distinct retries on an in-memory arm. No model, network or simulator install required."""

import json
from functools import partial

from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.conformance import check_catalog, check_tree

from .arm import NATIVE, BenchArm

# Two scripted drafts for "raise the tool 4 cm in 800 ms, then close halfway in 800 ms".
DRAFT = "tool.move_mm(up,40,800)\ntool.gripper.curl_pct(50)"
REVISED = "tool.move_mm(up,40,800ms)\ntool.gripper.curl_pct(50)"
# A stationary test fixture has an independently specified expected program.
REFERENCE = 'rcl("arm/0.2").tool.move(up,4cm,body,800ms).tool.gripper.curl(50%,800ms)'


def exercise(model, gain, revised=REVISED):
    arm = BenchArm(model, gain=gain)
    host = Adapter(arm)
    tree = host.observe()
    check_tree(tree)
    check_catalog(tree, host.catalog())
    snapshot = tree["snapshot"]

    # 1. No command was sent. The operator may submit a new draft.
    refusal = host.check(snapshot, DRAFT, syntax=COMPACT, preview=True)
    if refusal.get("error", {}).get("code") != "ARITY" or host.observe() != tree:
        raise RuntimeError("Expected a non-moving preflight rejection")
    summary = dict(model=model, first_error=refusal["error"]["code"])
    batch = dict(snapshot=snapshot, syntax=COMPACT, source=revised)
    check = host.check(**batch, preview=True)
    if check["status"] != "valid":
        return dict(summary, blocked=check["error"]["code"], ticks=arm.tick)
    comparison = host.compare(**batch, reference=REFERENCE, reference_syntax="rcl")
    if comparison["status"] != "match":
        return dict(summary, blocked=comparison["status"], ticks=arm.tick)

    # 2. A request was sent. Simulate losing the reply after the session recorded it.
    send = partial(host.run, request_id="lift-1", **batch)
    send()  # Deliberately discard. The client knows neither the result nor how far the arm moved.
    ticks_before_retry = arm.tick  # Test instrumentation, never passed to the operator.
    receipt = send()  # Identical ID and content, same live session, no reset in between.
    latest = host.observe()
    if (receipt["request_id"] != "lift-1" or receipt["before"] != snapshot
            or receipt["after"] != latest["snapshot"] or not receipt["reports"]
            or receipt["elapsed_ms"] != arm.tick*tree["scene"]["tick_ms"] or arm.tick != ticks_before_retry):
        raise RuntimeError("Receipt or clock mismatch")
    return dict(summary, status=receipt["status"], fault=receipt.get("error", {}).get("code"),
                rise_mm=round(receipt["reports"][0]["actual"][2]*1000, 3),
                gripper_pct=round(arm.closure()*100, 3), elapsed_ms=receipt["elapsed_ms"],
                ticks=arm.tick, extra_ticks=arm.tick-ticks_before_retry)


if __name__ == "__main__":
    for model in NATIVE:
        for gain in (1, 0.8):
            print(json.dumps(exercise(model, gain)))
