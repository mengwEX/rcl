"""Read a request at a height limit on two in-memory arms. No hardware is involved."""

import json
from dataclasses import asdict

from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.move_reference import from_move
from rcl.receipt import verify_success

from .arm import NATIVE, BenchArm

UP = "tool.move_mm(up,120,800ms)"
DOWN = "tool.move_mm(down,120,800ms)"


def run(model, answer):
    host = Adapter(BenchArm(model))

    def execute(key, source, before):
        receipt = host.run(key, before["snapshot"], source, syntax=COMPACT)
        after = host.observe()
        verify_success(before, source, receipt, after, request_id=key, syntax=COMPACT)
        return before, source, receipt, after

    execute("prepare", "tool.reach_mm(300,0,400,800ms)", host.observe())
    step = execute("up", UP, host.observe())
    movement = from_move(*step, request_id="up")
    full = movement.offer(step[-1], [UP, DOWN, "wait_ms(800)"])
    allowed, refused = full.preflight(host)
    view = full.intents(host.observe())  # The operator sees only this view and the request.
    latest = host.observe()
    decision = full.resolve_intent(answer, latest, allowed, refused)
    if decision.status == "selected":
        execute("next", decision.source, latest)
    end = host.observe()
    return dict(encoder=model, options=view["available"], answer=answer, result=asdict(decision),
                changed=end != step[-1], height_mm=round(end["scene"]["sites"]["tool"]["position_m"][2]*1000, 6))


if __name__ == "__main__":
    for model in NATIVE:
        for reply in ("intent(repeat)", "intent(opposite)", "decline()"):
            print(json.dumps(run(model, reply)))
