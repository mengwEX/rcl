"""Controlled comparison of anchor references and labels measured from registered RGB samples."""

from pathlib import Path

from ..contact import review
from ..report import read, require
from ..rsi import read_json
from . import transfer_study as study
from . import transfers
from .tasks import TASKS

CONFIRM = tuple((task, 28032+64*i+j) for i, task in enumerate(TASKS) for j in range(64))
METHODS = {k: k for k in transfers.REFERENCES}
PAIRS = [("plan", "linked"), ("linked", "attributes"), ("attributes", "aliases"),
         ("plan", "attributes"), ("plan", "aliases")]


def reference(root):
    policy = read_json(root/"transfer-policy.json")
    archive = review.collect(read(root/"transfer-development.jsonl.gz"))
    require(review.digest(archive) == policy["records"], "Changed plan controls")
    control = {"plan": archive["plan"]}
    study.check(control, {"plan": "plan"}, study.DEVELOP)
    return control


def main():
    p = study.parser()
    p.description = __doc__
    p.set_defaults(folder=Path("runs/references"))
    args = p.parse_args()
    study.run(args, "references", METHODS, CONFIRM, PAIRS, reference(args.root))


if __name__ == "__main__":
    main()
