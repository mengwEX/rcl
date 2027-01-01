"""Show a timed wait and a response for each available or blocked follow-up intent."""

import json

from benchmarks.walking import require

from . import move_choices as m
from . import move_context as h

DEV = range(64800, 64806)
TEST = range(64816, 64840)
ROOT = m.ROOT / "controls"
MODES = ("calls", "context", "timed", "guide")
REQUESTS = {
    "en": {
        "repeat": "Repeat that motion once. Use the original distance, duration and direction.",
        "opposite": "Reverse the direction of the last move. Use the same commanded length and time.",
        "wait": "Hold still for 800 ms without moving the robot.",
        "start_position": "Return the same tool to the world point where the move began. Take 800 ms.",
    },
    "zh": {
        "repeat": "刚才那步照原方向再来一次，距离和耗时按原指令。",
        "opposite": "沿刚才动作的反方向走一步，沿用原指令的距离和时间。",
        "wait": "原地不动，等 800 毫秒。",
        "start_position": "花 800 毫秒让同一个工具回到动作开始时所在的世界坐标点。",
    },
}


def scenario(robot, seed):
    require(robot in m.ROBOTS and (seed in DEV or seed in TEST), "Unknown motion control case")
    dev = seed in DEV
    i = seed-(DEV if dev else TEST).start
    case = h.scenario(robot, (h.DEV if dev else h.TEST).start+i)
    return {**case, "seed": seed, "mm": 24 if dev else (26, 34)[(i+i//6) % 2]}


def continuations(case, first, *, host=None, refusals=None):
    inventory, base, denied = h.continuations(case, first, host=host, refusals=refusals)
    result = {}
    for reverse in (False, True):
        for j, intent in enumerate(inventory):
            text, menu, lines = base[intent, reverse, "context"]
            controls = menu.controls(first["after"], denied)
            info = controls.describe(first["after"])
            state = json.loads(text)
            require(state["unavailable"] == info["unavailable"], "Unavailable entries changed")
            request = REQUESTS[case["language"]][intent]
            state["request"] = request
            given = {}
            full, _, _ = base[intent, reverse, "calls"]
            given["calls"] = m.prompt({**json.loads(full), "request": request}, None, lines)
            given["context"] = m.prompt(state, menu, lines)
            state["available"] = info["available"]
            given["timed"] = m.prompt(state, controls, lines)
            state["reply_by_intent"] = info["reply_by_intent"]
            given["guide"] = m.prompt(state, controls, lines)
            for mode in m.rotate(MODES, case["seed"]+j+2*int(reverse)):
                result[intent, reverse, mode] = given[mode]
    return inventory, result, denied


def summarize(records, marks, measurements):
    result = m.summarize(records, marks, measurements, earlier="calls", later="guide")
    result["vs_calls"] = result.pop("comparison")
    for other in ("context", "timed"):
        baseline = m.summarize(records, marks, measurements, earlier=other, later="guide")
        require(result["guide"] == baseline["guide"], "Different target counts")
        result[other] = baseline[other]
        result["vs_"+other] = baseline["comparison"]
    for mode in MODES:
        replies = [d["reply"] for r in records for d in r["decisions"] if d["mode"] == mode]
        for key in ("input_tokens", "output_tokens"):
            result[mode][key] = sum(item[key] for item in replies)
    for name in ("vs_calls", "vs_context", "vs_timed"):
        comparison = result[name]
        comparison["eligible"] = comparison.pop("favor_labels")
    # Without a refusal, both compact layouts can reach the same ceiling.
    timed = result["vs_timed"]
    result["prefer_guide"] = (result["vs_calls"]["eligible"] and result["vs_context"]["eligible"]
                              and timed["gained"] >= timed["lost"] and timed["both_gained"] >= timed["both_lost"]
                              and not timed["lost_waits"] and not timed["added_invalid"]
                              and result["guide"]["blocked"] == result["guide"]["correct_decline"])
    return result


if __name__ == "__main__":
    m.main(make_case=scenario, menus=continuations, report=summarize, splits=(DEV, TEST), root=ROOT,
           description=__doc__)
