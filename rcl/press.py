"""A timed press is measured at the switch, including its return to the released state."""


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


def report(step, action, cap, tick, samples):
    """A high run starts on its first high sample and ends on the next low sample."""
    goal, tolerance = action["hold_ms"], cap["tolerance_ms"]
    result = dict(step=step, action=action, unit="ms", goal=goal, actual=None, error=None,
                  tolerance=tolerance, status="failed")
    if samples is None:
        return result
    if (not isinstance(samples, (list, tuple)) or len(samples) != 1+action["ms"]//tick
            or not all(type(x) is bool for x in samples)):
        raise ValueError("Expected a switch sample at onset and after every press tick")
    starts = [i for i, high in enumerate(samples) if high and (i == 0 or not samples[i-1])]
    ends = [i for i, high in enumerate(samples) if not high and i and samples[i-1]]
    if samples[-1]:
        ends.append(len(samples)-1)
    actual = max(((b-a)*tick for a, b in zip(starts, ends)), default=0)
    valid = (not samples[0] and not samples[-1] and len(starts) == 1
             and starts[0]*tick >= cap["approach_ms"]
             and action["ms"]-ends[0]*tick >= cap["settle_ms"])
    passed = valid and abs(goal-actual) <= tolerance
    result.update(actual=actual, error=abs(goal-actual), active_samples=list(samples),
                  status="succeeded" if passed else "failed")
    return result
