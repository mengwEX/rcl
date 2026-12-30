"""Model-facing guide selection shared by the MCP client and its offline audit."""

from ..navigation import trials
from ..rsi import read_json
from . import fetch_trials, push
from .evidence import ROOT


def interface(task, learned=False, *, menu=False, both=False, reviewed=False):
    if reviewed and (not menu or not task.startswith("fetch-") or learned or both):
        raise ValueError("The count-only reviewer has its own Fetch menu")
    if both:
        from integrations.rua.contact import hands
        if task != "push" or learned or menu:
            raise ValueError("The two-hand guide is specific to Push")
        return hands.role(False), hands.message, push.feedback, push.LIMIT, True
    if task.startswith("table-"):
        from integrations.rua.tabletop import trials as tabletop
        from integrations.rua.tabletop.calibration import ROOT as TABLE_ROOT
        if learned and not menu:
            raise ValueError("Tabletop review changes require --menu")
        edits = ["menu"] if menu else []
        if learned:
            edits.extend(read_json(TABLE_ROOT/"table-policy.json")["rules"]["selected"])
        return (tabletop.role(edits), lambda *items: tabletop.message(*items, edits=edits),
                fetch_trials.feedback, tabletop.LIMIT, True)
    if menu:
        if not task.startswith("fetch-"):
            raise ValueError("The arm menu requires a Fetch or tabletop task")
        if reviewed:
            policy = read_json(ROOT/"refined-policy.json")[task.split("-")[1]]
            edits = policy["arms"][policy["chosen"]]
        else:
            edits = read_json(ROOT/"interaction-policy.json")["rules"]["selected"] if learned else []
        return (fetch_trials.role("menu", edits), lambda *items: fetch_trials.message("menu", *items, edits=edits),
                fetch_trials.feedback, fetch_trials.LIMIT, True)
    study = "fetch" if task.startswith("fetch-") else task
    edits = read_json(ROOT/f"{study}-policy.json")["rules"]["selected"] if learned else []
    if task == "push":
        return (push.STROKE, lambda *items: push.view(*items, edits=edits), push.feedback, push.LIMIT,
                "repeat" in edits)
    if task == "maze":
        return (trials.role(edits), lambda *items: trials.view(*items, edits=edits),
                lambda raw, reply: trials.feedback(raw, reply, edits), trials.LIMIT, True)
    return (fetch_trials.role("contact", edits),
            lambda *items: fetch_trials.message("contact", *items, edits=edits),
            fetch_trials.feedback, fetch_trials.LIMIT, True)
