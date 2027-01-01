"""Does naming an intent's frame distinguish a return from a reverse movement?"""

import json

from benchmarks.walking import require

from . import move_choices as m
from . import move_intents as q

DEV = range(65100, 65106)
TEST = range(65116, 65140)
ROOT = m.ROOT / "effects"
MODES = ("intent", "frame", "effects")
REQUESTS = {
    "en": {
        "repeat": "Another step the same way, with the same commanded length and time.",
        "opposite": "Go the other way along that body axis. Keep the requested distance and time.",
        "wait": "Stay still for the next 800 milliseconds.",
        "start_position": "Put that tool back at its original location in world coordinates over 800 milliseconds.",
    },
    "zh": {
        "repeat": "按原本给的方向、距离和用时，再走一遍。",
        "opposite": "按机身坐标沿相反方向走，距离和时间跟刚才要求的一样。",
        "wait": "接下来 800 毫秒不要动。",
        "start_position": "用 800 毫秒把刚才的工具送回它起步时的世界坐标。",
    },
}


def scenario(robot, seed):
    require(robot in m.ROBOTS and (seed in DEV or seed in TEST), "Unknown motion effect case")
    dev = seed in DEV
    i = seed - (DEV if dev else TEST).start
    case = q.scenario(robot, (q.DEV if dev else q.TEST).start + i)
    return {**case, "seed": seed, "mm": 26 if dev else (32, 35)[(i+i//6) % 2]}


def continuations(case, first, *, host=None, refusals=None):
    inventory, base, denied = q.continuations(case, first, host=host, refusals=refusals)
    prompts = {}
    for reverse in (False, True):
        for j, intent in enumerate(inventory):
            text, reader, lines = base[intent, reverse, "intent"]
            state = json.loads(text)
            state["request"] = REQUESTS[case["language"]][intent]
            descriptions = reader.full.intents(first["after"], effects=True)
            require(descriptions["available"] == state["available"], "Changed candidates")
            meanings = descriptions["effects"]
            frames = {k: v.get("frame", "hold") for k, v in meanings.items()}
            extra = {"intent": {}, "frame": {"frames": frames}, "effects": {"effects": meanings}}
            for mode in m.rotate(MODES, case["seed"]+j+2*int(reverse)):
                prompts[intent, reverse, mode] = m.prompt({**state, **extra[mode]}, reader, lines)
    return inventory, prompts, denied


def summarize(records, marks, measurements):
    result = q.compare_intents(records, marks, measurements, MODES)
    after = result["effects"]
    frame = result["vs_frame"]
    no_loss = all(after["intent"][key] >= n for other in ("intent", "frame")
                  for key, n in result[other]["intent"].items())
    result["prefer_effects"] = (
        result["vs_intent"]["favor_labels"] and no_loss and not frame["lost_waits"] and not frame["added_invalid"]
        and frame["gained"] >= frame["lost"] and frame["both_gained"] >= frame["both_lost"]
        and after["blocked"] == after["named_block"] and not after["wrong_block"]
        and not after["unnecessary_decline"] and not after["opposite_for_point"] and not after["point_for_opposite"]
        and after["intent"].get("start_position", 0) > result["intent"]["intent"].get("start_position", 0))
    return result


if __name__ == "__main__":
    m.main(make_case=scenario, menus=continuations, report=summarize, splits=(DEV, TEST), root=ROOT,
           description=__doc__)
