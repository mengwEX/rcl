"""Preserve the press prompts and vary only how the final wait is presented."""

from . import guides
from .study import run

TEST = tuple(range(40800, 40832))

if __name__ == "__main__":
    run("timers", guides.CLOCKS, test=TEST)
