"""Supersede an H1Hand request before dispatch or during a parallel group."""

import json

from rcl.compact import COMPACT
from rcl.receipt import verify_success
from rcl.sim import Humanoid

MOVE = "parallel(left.hand.index.move_mm(up,10),right.hand.index.move_mm(down,10))"
TAIL = "left.hand.index.curl_pct(40)"
PROGRAM = MOVE + "\n" + TAIL


def run(cut, *, seed=0):
    """Signal after cut ticks from the start of the 800 ms group. None keeps the original plan."""
    if cut is not None and (type(cut) is not int or cut not in range(41)):
        raise ValueError("Choose a tick from 0 through 40")
    elapsed = 0

    def tick(robot, plans):
        nonlocal elapsed
        elapsed += 20
        if cut is not None and elapsed == cut * 20:
            robot.revise(2)

    with Humanoid("stand", "h1hand", seed, fingertips=True) as robot:
        robot.revise(1)
        opening = robot.observe()
        stand = "body.stand(2000ms)"
        ready = robot.run("stand", opening["snapshot"], stand, syntax=COMPACT)
        before = robot.observe()
        verify_success(opening, stand, ready, before, request_id="stand", syntax=COMPACT)
        token = before["snapshot"]
        if before["instruction_revision"] != 1 or robot.check(token, PROGRAM, syntax=COMPACT)["status"] != "valid":
            raise RuntimeError("The first plan must pass preflight")
        if cut == 0:
            robot.revise(2)
        robot.on_tick = tick
        result = robot.run("pair", token, PROGRAM, syntax=COMPACT)
        robot.on_tick = None
        after = robot.observe()
        if (result["after"] != after["snapshot"] or robot.run("pair", token, PROGRAM, syntax=COMPACT) != result
                or robot.observe() != after or result["elapsed_ms"] != elapsed):
            raise RuntimeError("A repeat changed the result or the robot")
        if cut is None:
            verify_success(before, PROGRAM, result, after, request_id="pair", syntax=COMPACT)
            if len(result["reports"]) != 3:
                raise RuntimeError("Missing control movement")
        else:
            if (result["status"] != ("interrupted" if cut else "rejected") or result["error"]["code"] != "STALE"
                    or after["instruction_revision"] != 2 or elapsed != (800 if cut else 0)
                    or len(result["reports"]) != (2 if cut else 0)):
                raise RuntimeError(result)
            if cut and (result["error"]["step"] != 1 or
                        any(r["status"] != "succeeded" or r["step"] != 0 for r in result["reports"])):
                raise RuntimeError("Expected two completed reports from a single parallel group")
            hold = "wait_ms(160)"
            receipt = robot.run("continue", after["snapshot"], hold, syntax=COMPACT)
            verify_success(after, hold, receipt, robot.observe(), request_id="continue", syntax=COMPACT)
        return dict(cut_ms=None if cut is None else cut * 20, status=result["status"], elapsed_ms=elapsed,
                    remaining_group_ms=None if cut is None else elapsed - cut * 20,
                    reports=len(result["reports"]),
                    pads_mm=[round(r["actual"][2] * 1000, 3) for r in result["reports"][:2]])


if __name__ == "__main__":
    print(json.dumps([run(cut) for cut in (None, 0, 1, 20, 40)], indent=2))
