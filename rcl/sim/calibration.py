"""Read an explicitly selected device calibration for the local simulator."""

import json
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
