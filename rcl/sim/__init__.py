"""Optional MuJoCo adapter. Install with scripts/setup-sim.sh."""

__all__ = ["Humanoid"]


def __getattr__(name):
    if name == "Humanoid":
        from .robot import Humanoid
        return Humanoid
    raise AttributeError(name)
