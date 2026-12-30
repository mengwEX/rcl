"""Compare open substitution with complete, snapshot-bound program choices."""

from . import bindings, shared

METHODS = ("titles", "named", "reordered", *bindings.METHODS)
TEST = tuple(range(42368, 42432))
PAIRS = (("titles", "forms"), ("named", "forms"), ("reordered", "forms"),
         ("forms", "described"), ("described", "backwards"), ("titles", "described"),
         ("reordered", "described"), ("titles", "backwards"), ("reordered", "backwards"))


if __name__ == "__main__":
    shared.run("bindings", METHODS, test=TEST, pairs=PAIRS)
