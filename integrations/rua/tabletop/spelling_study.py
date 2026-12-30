"""Compare offering code alone, learning slot relations and presenting role-scoped tags."""

from . import shared, spelling

METHODS = ("reordered", "forms", *spelling.METHODS)
TEST = tuple(range(44416, 44480))
PAIRS = (("forms", "sources"), ("sources", "consistent"), ("sources", "all_tags"),
         ("consistent", "semantic"), ("all_tags", "semantic"), ("semantic", "opposite"),
         ("reordered", "sources"), ("reordered", "consistent"), ("reordered", "all_tags"),
         ("reordered", "semantic"), ("reordered", "opposite"))


if __name__ == "__main__":
    shared.run("spelling", METHODS, test=TEST, pairs=PAIRS)
