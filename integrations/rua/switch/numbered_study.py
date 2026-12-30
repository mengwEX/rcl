"""Compare complete calls and position-duration pairs, with both initial hold orders."""

from rcl import holds

from ..report import read, require
from . import echo, echo_study, numbered, study


def previous(root):
    """Diagnostic on archived responses only. Its counts confer no task credit."""
    from collections import Counter

    from rcl.language import RCLError
    from rcl.session import Session

    counts = Counter()
    records, = [e for e in read(root/"echo-development.jsonl.gz") if e["name"] == "channels"]
    for row in records["rows"]:
        turn = row["turns"][0]
        tree = turn["tree"]
        try:
            form = holds.offer(tree, numbered.PATH, "lever", 2)
            source = form.bind(turn["generation"]["raw"], tree)
        except RCLError as exc:
            counts[exc.detail["code"]] += 1
            continue
        host = Session()
        host._bind(tree)
        result = host.check(tree["snapshot"], source, syntax=host.catalog()["syntax"], preview=True)
        counts[result["status"]] += 1
    require(sum(counts.values()) == len(echo.DEV)*4, "Missing diagnostic inputs")
    print("Numbered form preflight only", dict(counts))
    return dict(counts)


def development(root, folder, stem, methods, dev, test):
    previous(root)
    return echo_study.development(root, folder, stem, methods, dev, test)


if __name__ == "__main__":
    study.run("numbered", numbered.METHODS, echo.DEV, numbered.TEST, choices=echo.CHOICES,
              prepare=development, evaluate=echo_study.report)
