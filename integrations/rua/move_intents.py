"""Read an intent before applying device constraints to a measured hand or tool move."""

import json
from dataclasses import dataclass

from benchmarks.walking import require
from rcl.move_reference import MotionOffer

from . import move_choices as m
from . import move_controls as c

DEV = range(65000, 65006)
TEST = range(65016, 65040)
ROOT = m.ROOT / "intents"
MODES = ("context", "visible", "intent")


def scenario(robot, seed):
    require(robot in m.ROBOTS and (seed in DEV or seed in TEST), "Unknown intent case")
    dev = seed in DEV
    i = seed-(DEV if dev else TEST).start
    case = c.scenario(robot, (c.DEV if dev else c.TEST).start+i)
    return {**case, "seed": seed, "mm": 24 if dev else (30, 36)[(i+i//6) % 2]}


@dataclass(frozen=True)
class Reader:
    """Translate a non-dispatch to the existing recorder's decline marker."""

    full: MotionOffer
    permitted: MotionOffer
    denied: tuple

    @property
    def choices(self):
        # Used only by the scripted control to supply exactly the intended label.
        return tuple(("intent(" + key[7:], source) for key, source in self.full.choices)

    def bind(self, answer, tree):
        result = self.full.resolve_intent(answer, tree, self.permitted, dict(self.denied))
        return result.source if result.status == "selected" else m.DECLINE


def continuations(case, first, *, host=None, refusals=None):
    inventory, base, denied = c.continuations(case, first, host=host, refusals=refusals)
    result = {}
    tree = first["after"]
    for reverse in (False, True):
        ordered = m.rotate(list(inventory.values()), case["seed"])[::-1 if reverse else 1]
        for j, intent in enumerate(inventory):
            previous = base[intent, reverse, "context"]
            text, menu, lines = previous
            full = menu.movement.offer(tree, ordered)
            reader = Reader(full, menu, tuple(denied.items()))
            state = json.loads(text)
            state["available"] = full.intents(tree)["available"]
            state["task"] = "Identify the requested intent. The host checks feasibility. Never choose a substitute."
            visible = m.prompt(state, reader, lines)
            del state["unavailable"]
            given = {"context": previous, "visible": visible, "intent": m.prompt(state, reader, lines)}
            for mode in m.rotate(MODES, case["seed"]+j+2*int(reverse)):
                result[intent, reverse, mode] = given[mode]
    return inventory, result, denied


def compare_intents(records, marks, measurements, modes):
    # A constrained intent and a voluntary decline both dispatch nothing. Distinguish
    # them using the validated reply. Blocking the wrong intent cannot earn credit.
    cells = [dict(item) for item in marks]
    decisions = [d for row in records for d in row["decisions"]]
    for item, d in zip(cells, decisions, strict=True):
        token = d["reply"]["raw"].strip()
        item["explicit"] = token == m.DECLINE
        item["resolved"] = d["code"] == m.DECLINE and not item["explicit"]
        if item["resolved"] and token != f'intent({item["intent"]})':
            item["follow"] = item["passed"] = item["correct_decline"] = False
    baseline, extra, candidate = modes
    result = m.summarize(records, cells, measurements, earlier=baseline, later=candidate)
    result["vs_"+baseline] = result.pop("comparison")
    other = m.summarize(records, cells, measurements, earlier=extra, later=candidate)
    result[extra] = other[extra]
    result["vs_"+extra] = other["comparison"]
    for mode in modes:
        current = [item for item in cells if item["mode"] == mode]
        result[mode].update(
            named_block=sum(i["resolved"] and i["correct_decline"] for i in current),
            direct_decline=sum(i["explicit"] and i["correct_decline"] for i in current),
            wrong_block=sum(i["resolved"] and not i["correct_decline"] for i in current))
        for key in ("input_tokens", "output_tokens"):
            result[mode][key] = sum(d["reply"][key] for d in decisions if d["mode"] == mode)
    return result


def summarize(records, marks, measurements):
    result = compare_intents(records, marks, measurements, MODES)
    candidate, visible = result["intent"], result["vs_visible"]
    result["prefer_intent"] = (result["vs_context"]["favor_labels"] and candidate["blocked"] > 0
        and candidate["named_block"] == candidate["blocked"] and visible["both_gained"] >= visible["both_lost"]
        and visible["gained"] >= visible["lost"] and not visible["lost_waits"] and not visible["added_invalid"]
        and not candidate["wrong_block"] and not candidate["unnecessary_decline"])
    return result


if __name__ == "__main__":
    m.main(make_case=scenario, menus=continuations, report=summarize, splits=(DEV, TEST), root=ROOT,
           description=__doc__)
