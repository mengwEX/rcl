"""A draft is an unexecuted proposal. Only a subsequent raw operator decision can move the robot."""

from rcl import RCLError, projection

from ..operator import mm

METHODS = ("checklist", "reread", "project")
REVIEW = """Before answering, check where each cube will finish and the requested order.
Returning a cube to its current position does not change the arrangement.
If a location was only temporary, include the later move away from it.
Write all needed transfers together within max_pairs, then wait_remaining() on a new line."""
REVISION = """An earlier draft has not run. Review it against the instruction. Write the complete program to execute,
even if the draft was correct. Use the latest measured locations. No explanation."""


def inspect(raw, tree, slots):
    """Expose an idealized point calculation, never task-specific desired positions or success flags."""
    try:
        p = projection.project(raw, tree, slots=slots)
    except RCLError as exc:
        return dict(error=exc.detail["code"])
    moves = [dict(cube=m["object"], near=m["near_before"], to=m["target"],
                  blocked_by=m["occupied_by"], already_there=m["already_near"]) for m in p["moves"]]
    final = p["projected_m"]
    return dict(moves=moves, assumed_final_mm=None if final is None else {k: mm(v) for k, v in final.items()},
                time_needed_ms=p["preview"]["planned_ms"])


def propose(raw, tree, slots, method):
    # Keep the same generator protocol as a normal dispatch without issuing any RPC.
    yield from ()
    reply = dict(status="previewed", legs=[], preview=None)
    if method == "project":
        reply["effect"] = inspect(raw, tree, slots-1)
    return reply


def revision(data, method):
    """Same first prompt as attributes. One review round consumes one dispatch slot."""
    if method == "checklist":
        return REVIEW
    history = data["attempts"]
    if not history or history[0]["status"] != "previewed":
        return ""
    draft, *actual = history
    data.update(attempts=actual, unexecuted_draft=draft["program"])
    extra = ""
    if method == "project":
        data["draft_projection"] = draft["effect"]
        extra = "\nThe draft projection assumes ideal placement. It does not know the requested goal or physics."
    return REVISION+"\n"+REVIEW+extra
