"""Assess complete handling scripts with independent observations at every dispatch."""

from pathlib import Path

from rcl import script
from rcl.language import RCLError

from ..contact import review
from ..report import read, require
from ..rsi import read_json
from . import transfer_study as study
from . import transfers
from .tasks import TASKS
from .trials import LIMIT

CONFIRM = tuple((task, 26688+64*i+j) for i, task in enumerate(TASKS) for j in range(64))
METHODS = {k: k for k in transfers.SCRIPTS}
PAIRS = [("separate", "lines"), ("lines", "stages"), ("stages", "moves"),
         ("separate", "stages"), ("separate", "moves")]


def diagnostic(rows):
    """Offline eligibility only. Never execute any hypothetical rewrites."""
    results = {}
    for row in rows:
        slots = LIMIT
        for i, t in enumerate(row["turns"]):
            result = t["result"]
            if result["status"] == "rejected":
                try:
                    script.prepare(t["generation"]["raw"], t["tree"], slots=slots)
                except RCLError as exc:
                    status = exc.detail["code"]
                else:
                    status = "valid"
                results.setdefault(status, []).append([row["seed"], i])
            slots -= max(1, len(result["legs"]))
    return results


def reference(root):
    policy = read_json(root/"transfer-policy.json")
    archive = review.collect(read(root/"transfer-development.jsonl.gz"))
    require(review.digest(archive) == policy["records"], "Wrong source archive")
    control = {"separate": archive["separate"]}
    study.check(control, {"separate": "separate"}, study.DEVELOP)
    counts = {k: len(v) for k, v in diagnostic(control["separate"]).items()}
    require(counts == dict(valid=41, BUDGET=92, SYNTAX=41, BATCH=24, ROLE=2), "Eligibility audit drift")
    print("Original rejected requests under script preflight", counts)
    return control


def main():
    p = study.parser()
    p.description = __doc__
    p.set_defaults(folder=Path("runs/script"))
    args = p.parse_args()
    study.run(args, "script", METHODS, CONFIRM, PAIRS, reference(args.root))


if __name__ == "__main__":
    main()
