"""Ask H1Hand to copy an observed pad movement with its other index finger."""

import json

from rcl.compact import COMPACT
from rcl.pad_reference import from_move
from rcl.receipt import verify_success


def run(seed=63601):
    from rcl.sim import Humanoid

    bot = Humanoid("stand", "h1hand", seed, fingertips=True, finger_names=True)

    def apply(key, source):
        before = bot.observe()
        receipt = bot.run(key, before["snapshot"], source, syntax=COMPACT)
        return before, source, receipt, bot.observe()

    try:
        verify_success(*apply("ready", "body.stand(2000ms)"), request_id="ready", syntax=COMPACT)
        opening = apply("open", "left.hand.index.move_mm(away_from_middle,6)")
        last = from_move(*opening, request_id="open")
        for i in range(10):
            key = f"wait{i}"
            last = last.after_wait(*apply(key, "wait_ms(80)"), request_id=key)
        other = "right.hand.index"
        calls = [f"{other}.move_mm(away_from_middle,{n})" for n in (last.requested_mm, last.measured_mm)]
        menu = last.offer(bot.observe(), other, list(dict.fromkeys(calls))+["wait_ms(800)"])
        source = menu.bind("@other.move_by(same_way,measured)", bot.observe())
        update = apply("copy", source)
        verify_success(*update, request_id="copy", syntax=COMPACT)
        repeated = from_move(*update, request_id="copy")
        reports = [row[2]["reports"][0] for row in (opening, update)]
        return dict(seed=seed, requested_mm=last.requested_mm, measured_mm=last.measured_mm, source=source,
                    copied_mm=repeated.measured_mm, axes=[r["action"]["direction"] for r in reports],
                    within_tolerance=all(r["error"] <= r["tolerance"] for r in reports))
    finally:
        bot.close()


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
