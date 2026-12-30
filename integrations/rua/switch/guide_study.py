"""Separate signature display, requested hold grouping and live RGB registration."""

from . import guides
from .study import run

TEST = tuple(range(40704, 40736))

if __name__ == "__main__":
    run("panels", guides.METHODS, test=TEST)
