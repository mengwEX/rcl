"""Independent instrument scoring. Values and time intervals come from simulation measurements."""

from ..report import require

TICK = 20
HORIZON = 1000
HOLDS = (400, 1000)
TOLERANCE = 180
SETTLE = 200
OVERHEAD = 2700
APPROACH = 1700
EARLIER = 1400
HIGH = .75
LOW = .35


def windows(motion):
    """Measure hysteretic activation independently of the public Boolean switch samples."""
    recorded = []
    first = None
    for i, angle in enumerate(motion):
        if first is None:
            if angle >= HIGH:
                first = i
        elif angle <= LOW:
            recorded.append((first, i))
            first = None
    if first is not None:
        recorded.append((first, len(motion)))
    return recorded


def score(trace, goals):
    """An activation, a hand contact and a release are all necessary."""
    angle, contact = trace["lever_rad"], trace["hand_contact"]
    require(len(angle) == len(contact) == trace["ticks"]+1 and not contact[0] and angle[0] < LOW,
            "Incorrect initial state or trace length")
    intervals = windows(angle)
    durations = [(b-a)*TICK for a, b in intervals]
    touches = [any(contact[max(1, a-5):min(a+2, b)]) for a, b in intervals]
    released = all(b+SETTLE//TICK < len(angle) and max(angle[b:b+SETTLE//TICK+1]) <= LOW
                   for _, b in intervals)
    gaps = all((c-b)*TICK >= SETTLE for (_, b), (c, _) in zip(intervals, intervals[1:]))
    timing = len(durations) == len(goals) and all(abs(v-g) <= TOLERANCE for v, g in zip(durations, goals))
    stable = trace["head_min_m"] >= 1.55 and trace["door_max_rad"] < .1 and not trace["terminated"]
    complete = trace["ticks"] == HORIZON and trace["truncated"] and stable
    rest = complete and max(map(abs, angle[-21:])) <= .25
    return dict(measured_ms=durations, touched=touches, released=bool(intervals and released and gaps),
                stable=stable, timing=timing, complete=complete, rest=rest,
                strict=bool(goals and all(touches) and timing and released and gaps and rest))
