"""Filter past examples only on visible geometric relations. All RCL calls stay enabled."""

from collections import Counter
from pathlib import Path

from ..contact import review
from ..report import read, require
from ..rsi import read_json
from . import lesson_study, lessons
from . import transfer_study as study
from .tasks import TASKS

CONFIRM = tuple((task, 41280+64*i+j) for i, task in enumerate(TASKS) for j in range(64))
METHODS = {k: k for k in lessons.FILTERED}
PAIRS = [("checked", "filtered"), ("examples", "filtered"), ("routine", "filtered_routine"),
         ("checked", "filtered_routine"), ("filtered", "filtered_routine")]


def reference(root):
    controls = lesson_study.reference(root)
    archive = review.collect(read(root/"lessons-development.jsonl.gz"))
    policy = read_json(root/"lessons-policy.json")
    require(review.digest(archive) == policy["records"] and review.digest(controls) == policy["control"],
            "Changed development examples")
    study.check(archive, lesson_study.METHODS, study.DEVELOP)
    samples = read_json(lessons.LIBRARY)
    counts = Counter()
    for row in archive["routine"]:
        turn = row["turns"][0]
        if row["task"] == "swap":
            require(turn["generation"]["raw"].strip().startswith("tool.routine(xy,"),
                    "Changed repeated-load diagnostic")
        available = lessons.support(turn["tree"])
        counts[row["task"], tuple(i for i, v in enumerate(samples) if lessons.compatible(v, available))] += 1
    require(counts == {("match", (1,)): 32, ("stack", (0,)): 32, ("swap", (2,)): 32},
            "Different development geometry")
    print("Development geometry identifies the task family", counts)
    return archive


def main():
    p = study.parser()
    p.description = __doc__
    p.set_defaults(folder=Path("runs/filtering"))
    args = p.parse_args()
    study.run(args, "filtering", METHODS, CONFIRM, PAIRS, reference(args.root))


if __name__ == "__main__":
    main()
