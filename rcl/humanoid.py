"""Two fictional humanoids for protocol tests. Values are not hardware limits."""

from math import radians

from .language import DIRECTIONS, PROFILE

FINGERS = ("thumb", "index", "middle", "ring", "little")
MODELS = ("dex", "grip")
SUPPORTS = ("both", "left", "right")


def _cap(lock, min_ms, reason=None, **params):
    cap = dict(enabled=reason is None, locks=[lock], min_ms=min_ms,
               max_ms=3000, **params)
    if reason:
        cap["reason"] = reason
    return cap


def _move(lock, limit, frame="body", reason=None):
    return _cap(lock, 150, reason, directions=list(DIRECTIONS), frame=frame,
                max_m=limit, tolerance_m=0.002 if frame == "body" else 0.0005)


def _rotate(lock, axes, degrees):
    return _cap(lock, 200, axes=list(axes), frame="body",
                max_rad=radians(degrees), tolerance_rad=radians(1))


def _curl(lock):
    return _cap(lock, 150, min_fraction=0, max_fraction=1, tolerance_fraction=0.02)


def make_tree(model, support, snapshot):
    if model not in MODELS or support not in SUPPORTS:
        raise ValueError("Unknown mock configuration")
    nodes = []

    def add(path, role, state=None, **actions):
        nodes.append(dict(path=path, role=role, state=state or {}, actions=actions))

    add("body", "body", {"support": support})
    add("head", "head", {"orientation_xyzw": [0, 0, 0, 1]},
        rotate=_rotate("head", "yz", 45))
    add("torso", "torso", {"orientation_xyzw": [0, 0, 0, 1]},
        rotate=_rotate("body", "z", 20))

    for side, sign in (("left", 1), ("right", -1)):
        add(side, "side")
        add(f"{side}.arm", "arm")
        hand = f"{side}.hand"
        add(hand, "hand", {"position_m": [0.3, sign * 0.24, 0.1],
                           "orientation_xyzw": [0, 0, 0, 1], "fraction": 0},
            move=_move(hand, 0.15 if model == "dex" else 0.10),
            rotate=_rotate(hand, "xyz", 60), curl=_curl(hand))
        if model == "dex":
            for i, finger in enumerate(FINGERS):
                path = f"{hand}.{finger}"
                add(path, "finger", {"fraction": 0, "position_m": [
                    0.09, round(sign * (i - 2) * 0.02, 3), 0]},
                    move=_move(path, 0.015, frame="hand"), curl=_curl(path))
        add(f"{side}.thigh", "thigh")
        locked = support in (side, "both")
        ankle = [0, sign * 0.12, -0.8]
        add(f"{side}.shin", "shin", {"position_m": ankle.copy()},
            move=_move("body", 0.05, reason="SUPPORT_LOCKED" if locked else None))
        add(f"{side}.foot", "foot", {"position_m": ankle.copy(),
                                     "contact": locked},
            step=_cap("body", 600, None if support == "both" else "REQUIRES_BOTH",
                      directions=["forward", "back", side], frame="body",
                      max_m=0.12, tolerance_m=0.005))
    return dict(profile=PROFILE, robot=model, snapshot=snapshot, nodes=nodes)
