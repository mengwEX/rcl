"""Test clear names, bounded patterns, and listing order on the shared fixture."""

from . import patterns, shared

METHODS = ("per_move", *patterns.METHODS)
TEST = tuple(range(42048, 42112))
PAIRS = (("per_move", "titles"), ("titles", "named"), ("anonymous", "named"),
         ("named", "reordered"), ("per_move", "named"), ("per_move", "reordered"))


if __name__ == "__main__":
    shared.run("patterns", METHODS, test=TEST, pairs=PAIRS)
