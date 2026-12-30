"""Repeat lamp history with the complete Cartesian product of supported two-press calls."""

from . import echo, echo_study, study

METHODS = ("channels", *echo.COPIES)
TEST = tuple(range(43840, 43856))


if __name__ == "__main__":
    study.run("recall", METHODS, echo.DEV, TEST, choices=echo.CHOICES,
              prepare=echo_study.development, evaluate=echo_study.report)
