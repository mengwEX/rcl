"""Read an explicitly selected device calibration for the local simulator."""

import json
import math
from pathlib import Path

from ..profiles import SCENE_PROFILE
from ..sweep import check_sweep


def load_sweep(file, robot, task, profile=SCENE_PROFILE):
    if file is None:
        return None
    if task != "push" or profile != SCENE_PROFILE:
        raise ValueError("Sweep requires --task push and humanoid/0.2")
    data = json.loads(Path(file).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != {"robot", "sweep"} or data["robot"] != robot:
        raise ValueError(f"Expected a sweep calibration for {robot}")
    check_sweep(data["sweep"], dict(max_points=8, min_segment_ms=100, min_ms=100, max_ms=10000), 20)
    return data["sweep"]


def push_settings(args):
    """Keep controller-specific calibration files separate even on the same robot."""
    profile = getattr(args, "profile", SCENE_PROFILE)
    finger_names = getattr(args, "finger_names", False)
    if finger_names and not getattr(args, "fingertips", False):
        raise ValueError("--finger-names requires --fingertips")
    if getattr(args, "fingertips", False):
        if (args.task != "stand" or args.robot != "h1hand" or profile != SCENE_PROFILE
                or args.sweep_calibration is not None or args.two_hands is not None or args.compensate):
            raise ValueError("--fingertips requires H1Hand Stand and humanoid/0.2 without Reach/Push options")
        return dict(fingertips=True, finger_names=True) if finger_names else dict(fingertips=True)
    if args.two_hands is None:
        return dict(sweep=load_sweep(args.sweep_calibration, args.robot, args.task, profile))
    if (args.task != "push" or args.robot not in ("h1", "h1hand") or profile != SCENE_PROFILE or
            args.sweep_calibration or args.compensate):
        raise ValueError("--two-hands requires humanoid/0.2 Push without single-hand options")
    data = json.loads(Path(args.two_hands).read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or set(data) != {"robot", "policy", "sweep", "park_m"}
            or data["robot"] != args.robot or data["policy"] != "reach_double_absolute"):
        raise ValueError(f"Expected a two-hand calibration for {args.robot}")
    park = data["park_m"]
    if (not isinstance(park, list) or len(park) != 3 or not all(type(v) in (int, float) and math.isfinite(v)
                                                               for v in park) or
            not (0 <= park[0] <= 2 and 0 <= park[1] <= 1 and .8 <= park[2] <= 1.2)):
        raise ValueError("Invalid two-hand parking target")
    check_sweep(data["sweep"], dict(max_points=8, min_segment_ms=100, min_ms=100, max_ms=10000), 20)
    return dict(two_hands=True, park_m=park, sweep=data["sweep"])
