"""A timed press is measured at the switch, including its return to the released state."""

from .language import MAX_ITEMS, MAX_MS


def check_press(node, cap, scene):
    tick = scene["tick_ms"]
    refs = cap.get("refs")
    holds = cap.get("holds_ms")
    overhead = cap.get("overhead_ms")
    tolerance = cap.get("tolerance_ms")
    settle = cap.get("settle_ms")
    approach = cap.get("approach_ms")
    if (node["path"] not in scene["sites"] or not isinstance(refs, list) or not refs or
            not all(isinstance(k, str) and scene["objects"].get(k, {}).get("role") == "target" for k in refs)
            or len(set(refs)) != len(refs)):
        raise ValueError("Press needs a measured tool and distinct registered target IDs")
    states = node["state"].get("switches")
    if not isinstance(states, dict) or set(states) != set(refs) or not all(type(v) is bool for v in states.values()):
        raise ValueError("Each registered switch needs a current Boolean measurement")
    if (not isinstance(holds, list) or not 1 <= len(holds) <= 16 or
            not all(type(ms) is int and ms >= 0 and ms % tick == 0
                    for ms in [overhead, tolerance, settle, approach, *holds])
            or sorted(set(holds)) != holds or not settle or approach+settle > overhead
            or not tolerance < holds[0] or any(b-a <= 2*tolerance for a, b in zip(holds, holds[1:]))
            or cap["min_ms"] != overhead+holds[0] or cap["max_ms"] != overhead+holds[-1]
            or cap.get("default_ms") not in [overhead+v for v in holds]):
        raise ValueError("Invalid press timings or overlapping hold windows")
    maximum = cap.get("max_presses", 1)
    if (type(maximum) is not int or not 1 <= maximum <= MAX_ITEMS or
            maximum*cap["min_ms"] > MAX_MS):
        raise ValueError("A press series must fit at least at its minimum duration")
    if "contact_window_ms" in cap:
        window = cap["contact_window_ms"]
        if (not isinstance(window, list) or len(window) != 2 or
                not all(type(v) is int and v >= 0 and v % tick == 0 for v in window) or
                window[0] > approach or window[1] >= holds[0]-tolerance):
            raise ValueError("Expected an on-grid contact window around switch activation")
    if "pair_skew_ms" in cap:
        skew = cap["pair_skew_ms"]
        if ("contact_window_ms" not in cap or type(skew) is not int or skew % tick
                or not 0 <= skew < holds[0]-tolerance):
            raise ValueError("Paired presses need contact evidence and an on-grid edge tolerance below the shortest hold")


def skew_ms(first, second, tick):
    """Compare both activation edges of two verified high runs on the same clock."""
    def edges(report):
        values = report["active_samples"]
        return values.index(True), len(values)-values[::-1].index(True)

    start, end = edges(first)
    other_start, other_end = edges(second)
    return max(abs(start-other_start), abs(end-other_end))*tick


def _samples(values, count):
    if (not isinstance(values, (list, tuple)) or len(values) != count or
            not all(type(x) is bool for x in values)):
        raise ValueError("Expected a Boolean reading at onset and after every press tick")
    return list(values)


def report(step, action, cap, tick, samples):
    """A high run starts on its first high sample and ends on the next low sample."""
    goal, tolerance = action["hold_ms"], cap["tolerance_ms"]
    result = dict(step=step, action=action, unit="ms", goal=goal, actual=None, error=None,
                  tolerance=tolerance, status="failed")
    if samples is None:
        return result
    count = 1+action["ms"]//tick
    if "contact_window_ms" in cap:
        if not isinstance(samples, dict) or set(samples) != {"active_samples", "contact_samples"}:
            raise ValueError("Expected aligned switch and contact readings")
        contacts = _samples(samples["contact_samples"], count)
        samples = samples["active_samples"]
    samples = _samples(samples, count)
    starts = [i for i, high in enumerate(samples) if high and (i == 0 or not samples[i-1])]
    ends = [i for i, high in enumerate(samples) if not high and i and samples[i-1]]
    if samples[-1]:
        ends.append(len(samples)-1)
    actual = max(((b-a)*tick for a, b in zip(starts, ends)), default=0)
    valid = (not samples[0] and not samples[-1] and len(starts) == 1
             and starts[0]*tick >= cap["approach_ms"]
             and action["ms"]-ends[0]*tick >= cap["settle_ms"])
    if "contact_window_ms" in cap:
        before, after = [v//tick for v in cap["contact_window_ms"]]
        # Exclude both a stale sample at onset and any contact after release.
        verified = (len(starts) == 1 and
                    any(contacts[max(1, starts[0]-before):min(ends[0], starts[0]+after+1)]))
        result.update(contact_verified=verified, contact_samples=contacts)
        valid = valid and verified
    passed = valid and abs(goal-actual) <= tolerance
    result.update(actual=actual, error=abs(goal-actual), active_samples=samples,
                  status="succeeded" if passed else "failed")
    return result
