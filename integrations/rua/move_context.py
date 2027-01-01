"""Test whether quoting a completed command changes the choice of the next motion."""

import json

from benchmarks.walking import require

from . import move_choices as m

DEV = range(64500, 64506)
TEST = range(64516, 64540)
ROOT = m.ROOT / "context"
MODES = ("calls", "labels", "context")


def scenario(robot, seed):
    require(robot in m.ROBOTS and (seed in DEV or seed in TEST), "Unknown context case")
    dev = seed in DEV
    i = seed-(DEV if dev else TEST).start
    lang = (i//2) % 2 if dev else i//12
    side = i % 2 if dev else (i//6) % 2
    return {"robot": robot, "seed": seed, "side": ("left", "right")[side],
            "axis": m.AXES[i % 6], "language": ("en", "zh")[lang],
            "mm": 24 if dev else (22, 32)[(i+lang) % 2]}


def continuations(case, first, *, host=None, refusals=None):
    inventory, base, refused = m.continuations(case, first, host=host, refusals=refusals)
    result = {}
    for reverse in (False, True):
        for j, intent in enumerate(inventory):
            text, menu, lines = base[intent, reverse, "labels"]
            state = json.loads(text)
            information = menu.context(first["after"], refused)
            # Identical goal, measurements, legal actions and decoder. Only the old
            # line and the format for any unavailable targets differ.
            require(state.pop("previous") == first["source"] and state["unavailable"] == refused
                    and state["available"] == [*information["available"], m.DECLINE],
                    "Context mismatch")
            state["unavailable"] = information["unavailable"]
            structured = m.prompt(state, menu, lines)
            for mode in m.rotate(MODES, case["seed"]+j+int(reverse)):
                key = intent, reverse, mode
                result[key] = structured if mode == "context" else base[key]
    return inventory, result, refused


def summarize(records, marks, measurements):
    result = m.summarize(records, marks, measurements, earlier="calls", later="context")
    relative = m.summarize(records, marks, measurements, earlier="labels", later="context")
    require(result["context"] == relative["context"], "Context counts changed")
    result["labels"] = relative["labels"]
    for key, summary in (("vs_calls", result.pop("comparison")), ("vs_labels", relative["comparison"])):
        summary["eligible"] = summary.pop("favor_labels")
        result[key] = summary
    for mode in MODES:
        decisions = [(d, r["first"]["source"]) for r in records for d in r["decisions"] if d["mode"] == mode]
        result[mode].update(
            invalid_previous=sum(d["code"] is None and d["reply"]["raw"].strip() == old for d, old in decisions),
            input_tokens=sum(d["reply"]["input_tokens"] for d, _ in decisions),
            output_tokens=sum(d["reply"]["output_tokens"] for d, _ in decisions))
    result["prefer_context"] = result["vs_calls"]["eligible"] and result["vs_labels"]["eligible"]
    return result


if __name__ == "__main__":
    m.main(make_case=scenario, menus=continuations, report=summarize, splits=(DEV, TEST), root=ROOT,
           description=__doc__)
