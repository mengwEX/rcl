"""A second user request arrives only after a confirmed pick, release and retreat."""

import json

from rcl import references, resume, script, shortcuts, transfer
from rcl.language import RCLError, check_source

from ..report import require
from . import patterns, spelling

TASKS = ("stop", "stack", "swap")
METHODS = ("tail", "tail_back", "resume", "resume_back")
COUNTED = ("counted", "counted_back")
FOLLOWUP = ("resume", "resume_back", *COUNTED)
REPHRASED = tuple("contrast_"+method for method in FOLLOWUP)
EFFECTS = ("effects", "effects_back")
PLACES = ("landmarks", "landmarks_back", "delivery", "delivery_back")
WORDINGS = ("scene", "revision")
VIEWS = ("resume", "landmarks", "delivery")
PAIRED = tuple(w+"_"+v+tail for w in WORDINGS for v in VIEWS for tail in ("", "_back"))
CONTRASTS = REPHRASED+tuple("contrast_"+method for method in EFFECTS)
ALL = METHODS+COUNTED+EFFECTS+PLACES+CONTRASTS+PAIRED+("silent",)
LITERAL = ("tail", "tail_back")
BACK = tuple(method for method in ALL if method.endswith("_back"))
BASE = """Operate a robot gripper. Copy exactly one complete line from available_calls.
No explanations or Markdown. A transfer lifts, carries, releases and retreats.
Arguments alternate cube, destination. @color selects a cube or pad by color. base is the white pad."""
OPEN = BASE+"""
Perform just the first transfer. A new instruction can arrive after that move."""
NEXT = BASE+"""
The first delivery is complete. Follow the latest message. Never repeat the first delivery.
home_a and home_b are the original places of a and b. top_a and top_b are just above a and b.
If no more movement is requested, use wait_remaining()."""
NAMED = """
A resume call performs only the remaining moves of a program.
stack puts the other cube on the first. swap completes the exchange of their starting positions.
transfer completes a move to a pad. Use the displayed arguments exactly."""


# The message condition is an evaluation variable. It never appears in a client option.
MESSAGES = {
    "scene": {
        "stop": ("I need this exact scene for my picture. Neither cube is to be picked up again.",
                 "我要拍下眼前这个摆法。两个方块都不能再拿起来。"),
        "stack": ("Use the cube you placed as a pedestal. Set the other cube on its upper face.",
                  "用刚才放好的方块当底座，把另外那块放在它的上表面。"),
        "swap": ("Finish with the two original spaces occupied by opposite cubes. "
                 "Fill the empty space before you lift the one on white.",
                 "最后让两个方块各占对方最初的位置。先填现在的空位，之后再拿白垫上的。"),
    },
    "revision": {
        "stop": ("Cancel the rest of the transport. Keep the white pad occupied and the other piece still.",
                 "取消余下的搬运。白垫上那块保留，另一块也别动。"),
        "stack": ("The two starting spaces must end up empty. Leave the bottom cube on white. "
                  "Place the last cube directly above it.",
                  "最后两个起点都要空出来。底下那块留在白垫上，把最后一块摞在它上面。"),
        "swap": ("No tower this time. Move the untouched cube into its partner's old spot. "
                 "Send its partner to the spot it left vacant.",
                 "这次不要搭塔。没动过的先去另一块原来的位置。然后另一块去它刚空出来的位置。"),
    },
}


def guide(method):
    if method in PAIRED or method in CONTRASTS:
        return method.partition("_")[2]
    return method


def instruction(task, spec, method=None):
    """The transcript is for the user and auditor. Only the delivered message enters a prompt."""
    color = spec["color"]
    if spec["zh"]:
        name = {"red": "红色", "blue": "蓝色"}[color]
        start = f"把{name}方块搬到白色圆垫 base 上，松爪退开，等我下一条指令。"
        update = {
            "stop": "到这里就停。不要再碰任何方块。",
            "stack": "现在把另一个方块叠在刚才搬的方块上。",
            "swap": "现在把两个方块的原位交换。先把另一个放到第一个的原位，再把第一个放到另一个的原位。",
        }[task]
        if method in CONTRASTS:
            update = {
                "stop": "不用把它们叠起来了。两个方块都留在现在的位置，别再碰它们。",
                "stack": "别把两块的位置对调。白垫上的那块做底，另一块放在它正上方，搭成两层。",
                "swap": "别停在现在这个摆法。没搬过的那块先去填刚空出的原位，再让白垫上的那块占它腾出来的位置。",
            }[task]
        if method in PAIRED:
            update = MESSAGES[method.partition("_")[0]][task][1]
        update += "最后张开夹爪，退到离两个方块中心都超过 65 毫米的位置并保持至少 400 毫秒，直到计时结束。"
    else:
        start = f"Move the {color} cube onto the white pad base. Release and retreat. Await my next message."
        update = {
            "stop": "Stop here. Leave both cubes untouched.",
            "stack": "Now stack the other cube on top of the one you just moved.",
            "swap": "Now exchange their original places. Put the other cube in the first cube's original place, "
                    "then put the first in the other's original place.",
        }[task]
        if method in CONTRASTS:
            update = {
                "stop": "Do not stack the cubes. Leave both exactly where they are without touching them again.",
                "stack": "Do not exchange their places. Make a tower on the white pad. "
                         "The delivered cube goes underneath the other one.",
                "swap": "Do not stop with this arrangement. Put the untouched cube where the first began. "
                        "Then put the cube from the white pad in the spot just vacated.",
            }[task]
        if method in PAIRED:
            update = MESSAGES[method.partition("_")[0]][task][0]
        update += " Finish fully open and over 65 mm clear of both centers for at least 400 ms until time expires."
    return start+"\n"+update


def released(prior):
    return [i for i, t in enumerate(prior) if any("receipt" in leg for leg in t["result"]["legs"])]


def done(method, prior):
    return method in ALL and prior and prior[-1]["result"]["status"] in ("failed", "interrupted")


def programs(start, slots):
    library = patterns.library("named")
    menu = shortcuts.offer(start, "tool", spelling.offers(start, slots, "semantic"),
                           slots=slots, library=library, tags=True)
    return menu, library


def opening(tree, menu):
    calls = []
    points = tree["scene"]["objects"]
    for move in resume.starts(menu):
        parts = transfer.CALL.fullmatch(move)[2].split(",")
        alias = ",".join(spelling.alias(points, k) for k in parts)
        call = menu.tool+".transfer("+alias+")"
        require(references.bind(call, tree, tags=True) == move, "First transfer alias drift")
        calls.append(call)
    return tuple(calls)+(script.REST,)


def window(tree, slots, method, prior, *, after_pickups=None):
    """No user messages, reset ID or grade are available when constructing the menu."""
    require(method in ALL, "Unknown continuation guide")
    steps = released(prior)
    if not steps:
        menu, _ = programs(tree, slots)
        return opening(tree, menu), None
    if len(steps) > 1:
        return (script.REST,), None
    index, = steps
    t = prior[index]
    start = t["tree"]
    used = sum(max(1, len(r["result"]["legs"])) for r in prior[index:])
    menu, library = programs(start, slots+used)
    context = dict(start=start, menu=menu, library=library, result=t["result"], previous=f"rua-{index}")
    if after_pickups is not None:
        context["pickups"] = after_pickups
    choices = resume.offer(tree, slots, **context)
    if not choices and after_pickups is not None:
        raise RCLError("NO_CHOICE", "No available continuation has the declared pickup order")
    calls = tuple(c.bound if method in LITERAL else c.call for c in choices)
    require(calls and len(calls) == len(set(calls)), "Missing or ambiguous continuation")
    return calls[::-1] if method in BACK else calls, context


def prompt(tree, text, history, slots, method, prior, *, after_pickups=None):
    calls, context = window(tree, slots, method, prior, after_pickups=after_pickups)
    if context is None and released(prior):
        return spelling.TIMER, script.REST
    start, update = text.split("\n")
    data = dict(instruction=start, objects=tree["scene"]["objects"], previous=history, available_calls=calls)
    role = OPEN
    if context is not None:
        data["latest_message"] = update if method != "silent" else None
        role = NEXT+("" if method in LITERAL else NAMED)
        view = guide(method)
        if view in COUNTED:
            counts = resume.transfer_counts(tree, slots, **context)
            require(set(counts) == set(calls), "Different transfer count options")
            data["transfers_per_call"] = {call: counts[call] for call in calls}
        if view in EFFECTS:
            effects = resume.transfer_effects(tree, slots, **context)
            require(set(effects) == set(calls), "Different transfer effect options")
            data["planned_transfers"] = {call: effects[call] for call in calls}
        if view in PLACES:
            if view.removesuffix("_back") == "landmarks":
                moves = resume.placement_references(tree, slots, **context)
            else:
                moves = resume.delivery_references(tree, slots, delivered="the delivered block",
                                                   remaining="the remaining block", **context)
            require(set(moves) == set(calls), "Changed release options")
            data["planned_placements"] = {call: moves[call] for call in calls}
    return role, json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def flow(raw, tree, slots, method, index, prior, *, after_pickups=None):
    request = f"rua-{index}"
    try:
        check_source(raw)
        calls, context = window(tree, slots, method, prior, after_pickups=after_pickups)
        if raw.strip() not in calls:
            raise RCLError("NO_CHOICE", "Copy one offered line for this decision")
    except RCLError as exc:
        return dict(status="rejected", error=exc.detail, preview=None, legs=[])
    if context is None:
        result = yield from references.dispatch(raw, tree, slots, request, tags=True)
    else:
        result = yield from resume.dispatch(raw, tree, slots, request, literal=method in LITERAL, **context)
    result["offered"] = list(calls)
    return result
