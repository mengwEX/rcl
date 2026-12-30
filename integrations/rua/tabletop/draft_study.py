"""Compare a single prompt, an extra review call and a dry run with projected positions."""

from collections import Counter
from pathlib import Path

from ..contact import review
from ..report import read, require
from ..rsi import read_json
from . import drafts
from . import transfer_study as study
from .tasks import TASKS

CONFIRM = tuple((task, 31488+64*i+j) for i, task in enumerate(TASKS) for j in range(64))
METHODS = {k: k for k in drafts.METHODS}
PAIRS = [("attributes", "checklist"), ("checklist", "reread"), ("reread", "project"),
         ("attributes", "project"), ("checklist", "project")]


def diagnostic(root):
    policy = read_json(root/"transfer-policy.json")
    previous = review.collect(read(root/"transfer-development.jsonl.gz"))
    require(review.digest(previous) == policy["records"], "Changed transfer development archive")
    counts = Counter()
    for r in previous["plan"]:
        t = r["turns"][0]
        effect = drafts.inspect(t["generation"]["raw"], t["tree"], 18)
        warning = effect.get("error")
        if not warning:
            warning = "near" if any(m["already_there"] for m in effect["moves"]) else "none"
        counts[r["task"], warning] += 1
    require(counts == {("match", "none"): 32, ("stack", "none"): 32, ("swap", "near"): 23,
                       ("swap", "ARITY"): 2, ("swap", "none"): 7}, "Changed initial diagnostic")
    return counts


def reference(root):
    print("Draft diagnostics", diagnostic(root))
    policy = read_json(root/"references-policy.json")
    archive = review.collect(read(root/"references-development.jsonl.gz"))
    require(review.digest(archive) == policy["records"], "Changed registered controls")
    control = {"attributes": archive["attributes"]}
    study.check(control, {"attributes": "attributes"}, study.DEVELOP)
    return control


def main():
    p = study.parser()
    p.description = __doc__
    p.set_defaults(folder=Path("runs/drafts"))
    args = p.parse_args()
    study.run(args, "drafts", METHODS, CONFIRM, PAIRS, reference(args.root))


if __name__ == "__main__":
    main()
