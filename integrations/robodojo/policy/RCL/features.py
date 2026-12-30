"""Identical causal preprocessing for demonstrations and the public observation API."""

import re
from zlib import crc32

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

HORIZON = 8
TICK_MS = 40
IMAGE_WH = (96, 72)
LAGS = (1, 4, 8, 16, 32, 64)
SIDES = ("left", "right")
FIELDS = ("x", "y", "z", "w", "wx", "wy", "wz", "g")
TEXT_WIDTH = 512
POSITION_SCALE = np.array([0.3, 0.2, 0.2], np.float32)
# metres, rotation vector in radians, opening. Each delta is in world axes.
SCALE = np.asarray([0.08] * 3 + [0.4] * 3 + [0.4], np.float32)
STATE_WIDTH = len(SIDES) * (10 + len(LAGS) * len(SCALE)) + len(LAGS)


def image_features(rgb):
    if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[-1] != 3:
        raise ValueError("Expected an HWC RGB uint8 array")
    return cv2.resize(rgb, IMAGE_WH, interpolation=cv2.INTER_AREA)


def text_features(text):
    """Open word and character n-grams. No vocabulary of benchmark tasks."""
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    v = np.zeros(TEXT_WIDTH, np.float32)
    for word in tokens:
        w = "^" + word + "$"
        parts = [(word, 1.0)] + [(w[i:i+3], 0.5) for i in range(len(w)-2)]
        for part, weight in parts:
            h = crc32(part.encode("ascii"))
            v[h % TEXT_WIDTH] += weight if (h >> 16) & 1 else -weight
    return v / max(float(np.linalg.norm(v)), 1.0)


def rotation(x):
    """LeRobot and RoboDojo end-effector rows store xyz + wxyz + openness."""
    q = x[..., [4, 5, 6, 3]].reshape(-1, 4)
    return Rotation.from_quat(q)


def difference(target, start):
    """Return (position difference, shortest world rotation, opening difference)."""
    shape = target.shape[:-1]
    start = np.broadcast_to(start, target.shape)
    rv = (rotation(target) * rotation(start).inv()).as_rotvec().reshape(*shape, 3)
    return np.concatenate((target[..., :3]-start[..., :3], rv,
                           target[..., 7:]-start[..., 7:]), axis=-1).astype(np.float32)


def apply_delta(start, delta):
    shape = delta.shape[:-1]
    base = np.broadcast_to(start, (*shape, len(FIELDS)))
    rv = Rotation.from_rotvec(delta[..., 3:6].reshape(-1, 3))
    q = (rv * rotation(base)).as_quat().reshape(*shape, 4)[..., [3, 0, 1, 2]]
    return np.concatenate((base[..., :3]+delta[..., :3], q,
                           np.clip(base[..., 7:]+delta[..., 6:], 0, 1)), axis=-1)


def proprioception(states, indices):
    """states is one episode. A missing lookback repeats its first measurement."""
    indices = np.asarray(indices, dtype=np.int64)
    now = states[indices]
    lag = np.asarray(LAGS)
    past = states[np.maximum(0, indices[:, None] - lag)]
    # Two rotation matrix columns avoid the quaternion sign discontinuity.
    axes = rotation(now).as_matrix()[:, :, :2].reshape(*now.shape[:-1], 6)
    pose = np.concatenate(((now[..., :3] - [0, -0.2, 1.0]) / POSITION_SCALE, axes,
                           2 * now[..., 7:] - 1), axis=-1)
    rel = difference(past, now[:, None]) / SCALE
    factor = np.asarray([5, 1.75, 1, 0.65, 0.45, 0.35], np.float32)
    features = np.concatenate((pose.reshape(len(indices), -1),
                               (rel * factor[None, :, None, None]).reshape(len(indices), -1),
                               indices[:, None] >= lag), axis=1)
    return np.clip(features, -5, 5).astype(np.float32)
