"""Review simultaneous lifts and compare live checks, projected checks and model-visible pickup access."""

from pathlib import Path

from ..contact import review
from ..report import read, require
from ..rsi import read_json
from . import transfer_study as study
from . import transfers
from .completion import loads
from .tasks import TASKS

CONFIRM = tuple((task, 32640+64*i+j) for i, task in enumerate(TASKS) for j in range(64))
METHODS = {k: k for k in transfers.GUARDED}
PAIRS = [("stages", "column"), ("column", "preflight"), ("preflight", "access"),
         ("stages", "preflight"), ("stages", "access")]


def reference(root):
    policy = read_json(root/"script-policy.json")
    archive = review.collect(read(root/"script-development.jsonl.gz"))
    require(review.digest(archive) == policy["records"], "Changed development programs")
    control = {"stages": archive["stages"]}
    study.check(control, {"stages": "stages"}, study.DEVELOP)
    conflicts = [(r["seed"], n) for r in control["stages"] if (n := loads(r["trace"])[1])]
    require(conflicts == [(12851, 126), (12855, 126), (12858, 126)], "Development conflict drift")
    print("Original dual-load episodes and sample counts", conflicts)
    return control


def main():
    p = study.parser()
    p.description = __doc__
    p.set_defaults(folder=Path("runs/access"))
    args = p.parse_args()
    study.run(args, "access", METHODS, CONFIRM, PAIRS, reference(args.root))


if __name__ == "__main__":
    main()
