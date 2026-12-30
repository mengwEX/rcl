"""Compare transfer preflight, anonymized successful examples and learned load orders."""

from pathlib import Path

from ..contact import review
from ..report import read, require
from ..rsi import read_json
from . import lessons
from . import transfer_study as study
from .tasks import TASKS

CONFIRM = tuple((task, 37248+64*i+j) for i, task in enumerate(TASKS) for j in range(64))
METHODS = {k: k for k in lessons.METHODS}
PAIRS = [("attributes", "checked"), ("checked", "examples"), ("examples", "routine"),
         ("attributes", "examples"), ("attributes", "routine"), ("checked", "routine")]


def reference(root):
    def rows(stem, method):
        policy = read_json(root/f"{stem}-policy.json")
        archive = review.collect(read(root/f"{stem}-development.jsonl.gz"))
        require(review.digest(archive) == policy["records"], "Changed source programs")
        selected = archive[method]
        study.check({method: selected}, {method: method}, study.DEVELOP)
        return selected
    programs = rows("script", "moves")
    measured = rows("references", "attributes")
    examples, sources = lessons.derive(programs, measured)
    require(examples == read_json(lessons.LIBRARY), "Changed operator examples")
    print("Lessons", len(sources), "clean samples", examples)
    return {"attributes": measured}


def main():
    p = study.parser()
    p.description = __doc__
    p.set_defaults(folder=Path("runs/lessons"))
    args = p.parse_args()
    study.run(args, "lessons", METHODS, CONFIRM, PAIRS, reference(args.root))


if __name__ == "__main__":
    main()
