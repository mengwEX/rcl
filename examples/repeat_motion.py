"""Compare two ways to change direction on the in-memory arm tutorial."""

import json

from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.move_reference import from_move
from rcl.receipt import verify_success

from .arm import NATIVE, BenchArm

FIRST = "tool.move_mm(forward,25,800ms)"
CHOICES = [FIRST, "tool.move_mm(back,25,800ms)", "tool.reach_mm(300,0,250,800ms)", "wait_ms(800)"]


def run(model, label):
    # Lose a little of the first motion, then follow the next command exactly.
    driver = BenchArm(model, gain=.968)
    host = Adapter(driver)
    opening = host.observe()
    first = host.run("out", opening["snapshot"], FIRST, syntax=COMPACT)
    middle = host.observe()
    movement = from_move(opening, FIRST, first, middle, request_id="out")
    driver.gain = 1
    menu, _ = movement.offer(middle, CHOICES).preflight(host)
    source = menu.bind("select("+label+")", host.observe())
    receipt = host.run("next", middle["snapshot"], source, syntax=COMPACT)
    end = host.observe()
    verify_success(middle, source, receipt, end, request_id="next", syntax=COMPACT)

    def x(tree):
        return round(1000*tree["scene"]["sites"]["tool"]["position_m"][0], 6)

    return {"encoder": model, "choice": label, "source": source, "start_mm": x(opening),
            "middle_mm": x(middle), "end_mm": x(end)}


if __name__ == "__main__":
    for model in NATIVE:
        for label in ("repeat", "opposite", "start_position", "wait"):
            print(json.dumps(run(model, label)))
