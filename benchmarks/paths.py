"""Follow-up Push experiment. Use one RCL path per approach or retry."""

import numpy as np

from .agent import reach, xy


def path(points):
    fields = []
    for i, (xy_, z, ms) in enumerate(points):
        x, y = np.clip(xy_, [0.18, -0.88], [1.35, 0.88])
        kind = "to" if i == len(points) - 1 else "via"
        fields.append(f"{kind}({x:.5f}m,{y:.5f}m,{z:.3f}m,{ms}ms)")
    return ".left.hand.path(world," + ",".join(fields) + ")"


def push_path(scene, guarded=True, *, lag=0.23, shift=0.04, z=1.06, travel=1300,
              radius=0.28, correction=0.03, sweep_ms=900, approach_z=1.12):
    box, goal, _ = xy(scene)
    direction = (goal - box) / max(np.linalg.norm(goal - box), 1e-8)
    approach = box - lag * direction + [0, shift]
    scene = yield reach([0.36, approach[1]], z + 0.05, 500, False)
    scene = yield path([(approach, z, 1000), (goal + [0, shift], z, travel)])
    for _ in range(2):
        box, goal, hand = xy(scene)
        gap = np.linalg.norm(goal - box)
        if gap > 0.6 or scene["objects"]["box"]["position_m"][2] < 0.85:
            return
        # This task has a known tabletop x=[.4,1.4], y=[-1,1], and a 20 cm box.
        # Keep clearance for the box and the repositioning arc.
        if guarded and not (0.52 <= box[0] <= 1.14 and abs(box[1]) <= 0.60):
            return
        direction = (goal - box) / max(gap, 0.01)
        start = np.arctan2(*(hand - box)[::-1])
        end = np.arctan2(*(-direction)[::-1])
        turn = (end - start + np.pi) % (2 * np.pi) - np.pi
        points = [(box + radius * np.array([np.cos(t), np.sin(t)]), approach_z, 240)
                  for t in np.linspace(start, start + turn, 4)]
        points.extend([(box - radius * direction + [0, correction], 1.03, 600),
                       (goal + [0, correction], 1.03, sweep_ms)])
        scene = yield path(points)
