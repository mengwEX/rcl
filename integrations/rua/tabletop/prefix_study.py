"""Paired language review, argument length and order effects on one shared table."""

from . import prefixes, shared

METHODS = (*prefixes.PAIRED[0], *prefixes.METHODS)
TEST = tuple(range(44928, 44992))
PAIRS = (*prefixes.PAIRED, ("semantic", "renamed"), ("opposite", "renamed_back"),
         ("semantic", "short"), ("opposite", "short_back"), ("short", "revised"),
         ("short_back", "revised_back"), ("renamed", "revised"), ("renamed_back", "revised_back"),
         ("semantic", "revised"), ("opposite", "revised_back"))


if __name__ == "__main__":
    shared.run("prefixes", METHODS, test=TEST, pairs=PAIRS)
