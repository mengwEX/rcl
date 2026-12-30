"""Do exact row selections reduce menu echoes? Keep an identical-menu control and reverse order."""

from collections import Counter
from pathlib import Path

from ..contact import review
from ..report import read, require
from ..rsi import read_json
from . import menus, transfers
from . import transfer_study as study
from .tasks import TASKS
from .trials import LIMIT

CONFIRM = tuple((task, 34560+64*i+j) for i, task in enumerate(TASKS) for j in range(64))
METHODS = {k: k for k in menus.METHODS}
PAIRS = [("attributes", "literal"), ("attributes", "indexed"), ("attributes", "reverse"),
         ("literal", "indexed"), ("indexed", "reverse")]


def reference(root):
    original = review.collect(read(root/"transfer-development.jsonl.gz"))
    require(review.digest(original) == read_json(root/"transfer-policy.json")["records"], "Changed original menu")
    echoes = Counter()
    for row in original["pair"]:
        first = row["turns"][0]
        calls = transfers.offers(first["tree"], LIMIT, "pair")[0]
        if first["generation"]["raw"].strip().splitlines() == calls:
            echoes[row["task"]] += 1
    print("Exact first-answer echoes from single transfer menus", echoes)
    require(echoes == {"match": 11, "stack": 20, "swap": 10}, "Changed menu echoes")
    data = review.collect(read(root/"references-development.jsonl.gz"))
    require(review.digest(data) == read_json(root/"references-policy.json")["records"], "Changed reference control")
    control = {"attributes": data["attributes"]}
    study.check(control, {"attributes": "attributes"}, study.DEVELOP)
    return control


def main():
    p = study.parser()
    p.description = __doc__
    p.set_defaults(folder=Path("runs/selection"))
    args = p.parse_args()
    study.run(args, "selection", METHODS, CONFIRM, PAIRS, reference(args.root))


if __name__ == "__main__":
    main()
