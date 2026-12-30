"""World-space pose interpolation and physical measurements, xyzw quaternions."""

import math


def unit(q, tolerance=2e-6):
    if len(q) != 4 or not all(type(x) in (int, float) and math.isfinite(x) for x in q):
        raise ValueError("Expected four finite quaternion components")
    n = math.hypot(*q)
    if abs(n - 1) > tolerance:
        raise ValueError("Expected a unit quaternion")
    return [v/n for v in q]


def dot(p, q):
    return sum(a*b for a, b in zip(p, q))


def angle(p, q):
    return 2 * math.acos(min(1, abs(dot(unit(p), unit(q)))))


def slerp(p, q, t):
    """Shortest arc from p to q. An exact half turn follows the supplied sign."""
    if not 0 <= t <= 1:
        raise ValueError("Interpolation requires 0 <= t <= 1")
    p, q = unit(p), unit(q)
    d = dot(p, q)
    if d < 0:
        q = [-x for x in q]
    theta = math.acos(min(1, abs(d)))
    if theta < 1e-6:
        return unit([(1-t)*x + t*y for x, y in zip(p, q)])
    a = math.sin((1-t)*theta) / math.sin(theta)
    b = math.sin(t*theta) / math.sin(theta)
    return [a*x+b*y for x, y in zip(p, q)]


def interpolate(start, end, t):
    """Return a world pose with straight-line translation and spherical rotation."""
    a, b = start["position_m"], end["position_m"]
    q = slerp(start["orientation_xyzw"], end["orientation_xyzw"], t)
    return dict(position_m=[(1-t)*x+t*y for x, y in zip(a, b)], orientation_xyzw=q)
