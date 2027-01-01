"""Supersede two steps while one foot is in the air. Run only on simulated G1."""

import json
from pathlib import Path

from rcl.adapter import Adapter
from rcl.compact import COMPACT
from rcl.receipt import verify_revision, verify_success
from rcl.sim.backend import create
from rcl.sim.walking import G1Steps


def run(seed=11):
    def update(driver):
        if driver.episode.ticks == 60+120:  # 1.2 s stand, then 2.4 s into the first step.
            if driver.episode.support(driver.u) != "right":
                raise RuntimeError("Expected the left foot in the air")
            host.revise(2)

    def request(key, code, *, interrupted=False):
        start = host.observe()
        result = host.run(key, start["snapshot"], code, syntax=COMPACT)
        verify = verify_revision if interrupted else verify_success
        verify(start, code, result, host.observe(), request_id=key, syntax=COMPACT)
        return result

    with create("g1", "stand") as env:
        host = Adapter(G1Steps(env, seed, on_tick=update))
        host.revise(1)
        request("balance", "body.stand()")
        print(json.dumps(host.catalog()["calls"]["left.foot.step_mm"]))
        pair = (Path(__file__).with_name("sim") / "walk.rclc").read_text().strip()
        before = host.observe()
        infeasible = "left.foot.step_mm(forward,80)\n"*2
        if host.check(before["snapshot"], infeasible, syntax=COMPACT).get("error", {}).get("code") != "UNREACHABLE":
            raise RuntimeError("Missing stance limit")
        if host.observe() != before:
            raise RuntimeError("Preflight moved the robot")

        receipt = request("pair", pair, interrupted=True)
        landing, = receipt["reports"]
        print(receipt["status"], receipt["elapsed_ms"], "ms", landing["action"]["target"],
              "error", round(1000*landing["error"], 3), "mm")
        if receipt["elapsed_ms"] != 5000 or landing["status"] != "succeeded":
            raise RuntimeError("Expected exactly one landing")
        # The second foot never took off. Return the first from its current position.
        request("return", "left.foot.step_mm(back,60)")
        request("hold", "wait_ms(8800)")
        end = host.observe()
        print(end["scene"]["tick"], "ticks,", end["nodes"][0]["state"]["support"], "feet supporting")


if __name__ == "__main__":
    run()
