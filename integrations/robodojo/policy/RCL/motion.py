"""Generate a short RCL program, then compile its actual text into XPolicyLab targets."""

import math

import numpy as np

from rcl import dual

from .features import FIELDS, HORIZON, SIDES, TICK_MS, apply_delta

# Compression tolerances are measured against predicted samples only.
BUDGET = np.array([0.002, math.pi/180, 0.02])
# Leave room for decimal serialization and renormalization after parsing.
EDGE_LIMITS = BUDGET - [0.000002, 0.00001, 0.000001]
# Outer Cartesian envelope of the local simulation adapter. IK is the environment's job.
LOW = np.array([-1.2, -1.2, -0.2])
HIGH = np.array([1.2, 1.2, 1.9])


def align(rows):
    """Normalize end-effector poses. A zero quaternion has no physical meaning."""
    x = np.array(rows, dtype=np.float64, copy=True)
    if x.shape[-2:] != (len(SIDES), len(FIELDS)) or not np.isfinite(x).all():
        raise ValueError("Invalid dual-arm state")
    n = np.linalg.norm(x[..., 3:7], axis=-1, keepdims=True)
    if np.min(n) < 1e-7:
        raise ValueError("Missing end-effector orientation")
    x[..., 3:7] /= n
    x[..., 7] = np.clip(x[..., 7], 0, 1)
    return x


def state_dict(rows):
    return {side: dict(position_m=row[:3].tolist(), orientation_xyzw=row[[4, 5, 6, 3]].tolist(),
                       fraction=1-float(row[7])) for side, row in zip(SIDES, rows)}


def as_rows(state):
    result = []
    for side in SIDES:
        p = state[side]
        x, y, z, w = p["orientation_xyzw"]
        result.append([*p["position_m"], w, x, y, z, 1-p["fraction"]])
    return result


def observe(start):
    return dual.observe(state_dict(start), robot="arx_x5", tick_ms=TICK_MS,
                        low_m=LOW.tolist(), high_m=HIGH.tolist(),
                        tolerance_m=0.015, tolerance_rad=0.10, tolerance_fraction=0.08)


def errors(a, b):
    """Errors in metres, radians and opening fraction, invariant to quaternion sign."""
    dot = (a[..., 3:7]*b[..., 3:7]).sum(axis=-1)
    norm = np.linalg.norm(a[..., 3:7], axis=-1)*np.linalg.norm(b[..., 3:7], axis=-1)
    angle = 2*np.arccos(np.clip(abs(dot)/norm, 0, 1))
    return np.stack([np.linalg.norm(a[..., :3]-b[..., :3], axis=-1),
                     angle, abs(a[..., 7]-b[..., 7])], axis=-1)


def blend(a, b, t):
    """Batched linear position and closure plus shortest-arc orientation."""
    answer = a + (b-a)*t
    p, q = a[..., 3:7], b[..., 3:7]
    dot = (p*q).sum(axis=-1, keepdims=True)
    q = np.where(dot < 0, -q, q)
    theta = np.arccos(np.clip(abs(dot), 0, 1))
    # sinc weights remain well conditioned as the angle tends to zero.
    theta = theta / np.pi
    answer[..., 3:7] = ((1-t)*np.sinc((1-t)*theta)*p +
                        t*np.sinc(t*theta)*q) / np.sinc(theta)
    return answer


def compress(paths):
    """Shortest path in a DAG. Both arms and grippers must meet every bound.

    Input shape [batch, ticks + 1, arms, fields]. The first point is the
    measured pose. The returned knot indices always include the final target.
    """
    n, width = paths.shape[:2]
    if width < 2 or width > HORIZON + 1:
        raise ValueError("Expected one to eight target samples")
    cost = np.zeros((n, width), np.int32)
    parent = np.zeros((n, width), np.int32)
    # Contiguous one-tick edges always exist. Vectorize over samples and windows.
    valid = np.ones((n, width, width), bool)
    for length in range(2, width):
        t = (np.arange(1, length)/length).reshape(1, 1, -1, 1, 1)
        starts = np.arange(width-length)
        inside = starts[:, None] + np.arange(1, length)
        predicted = blend(paths[:, starts, None], paths[:, starts+length, None], t)
        valid[:, starts, starts+length] = (
            errors(predicted, paths[:, inside]) <= EDGE_LIMITS).all(axis=(2, 3, 4))
    for j in range(1, width):
        candidates = np.where(valid[:, :j, j], cost[:, :j], width)
        parent[:, j] = candidates.argmin(axis=1)
        cost[:, j] = 1 + candidates.min(axis=1)
    knots = []
    for row in parent:
        j = width - 1
        out = []
        while j:
            out.append(j)
            j = int(row[j])
        knots.append(out[::-1])
    return knots


def trajectory(starts, prediction):
    if not np.isfinite(prediction).all():
        raise ValueError("Non-finite model prediction")
    starts = align(starts)
    target = apply_delta(starts[:, None], prediction)
    target[..., :3] = np.clip(target[..., :3], LOW, HIGH)
    return np.concatenate((starts[:, None], target), axis=1)


def source_for(path, indices):
    knots = []
    prev = 0
    for t in indices:
        if not prev < t < len(path):
            raise ValueError("Knots must increase within the prediction horizon")
        knots.append(((t-prev)*TICK_MS, state_dict(path[t])))
        prev = t
    if prev != len(path)-1:
        raise ValueError("Missing final target")
    return dual.program(knots)


def execute_plan(path, indices):
    """Return the serialized source and sampled targets. Contacts remain unobserved."""
    tree = observe(path[0])
    source = source_for(path, indices)
    samples = dual.plan(source, tree)
    actions = np.asarray([as_rows(row) for row in samples], dtype=np.float32)
    if actions.shape != path[1:].shape:
        raise RuntimeError("RCL changed the command horizon")
    return source, actions


def predict_programs(starts, deltas):
    paths = trajectory(starts, deltas)
    return [execute_plan(path, indices) for path, indices in zip(paths, compress(paths))]
