"""Check the links and arithmetic of archived success receipts without a model or a robot."""

from collections import Counter

from rcl.compact import COMPACT
from rcl.receipt import verify_success

from .records import cases
from .report import require

# Episode, success, action report, wait-only and other receipt counts in each original archive.
COUNTS = {
    "rows": (768, 1854, 2622, 543, 0),
    "remap": (640, 1288, 1928, 324, 0),
    "finish": (720, 1448, 1257, 191, 153),
    "updates": (1152, 5477, 15162, 1145, 0),
}


def records(study, row):
    turns = row["turns"]
    for i, turn in enumerate(turns):
        before = turn["tree"]
        if study in ("rows", "remap"):
            if "receipt" in turn:
                source = turn.get("bound") or turn["generation"]["raw"]
                after = turns[i+1]["tree"] if i+1 < len(turns) else row["end"]
                yield before, source, turn["receipt"], after, f"rua-{i}"
            continue
        for j, leg in enumerate(turn["result"]["legs"], 1):
            if "receipt" in leg:
                source = leg["source"]
                key = f"rua-{i}-{j}"
                if study == "updates" and source.startswith("wait_ms("):
                    # A wait_remaining script emits a separate one-leg part.
                    key = f"rua-{i}-{j-1}-1"
                yield before, source, leg["receipt"], leg["after"], key
                before = leg["after"]


def audit(study):
    stats = Counter()
    for *_, row in cases(study):
        stats["episodes"] += 1
        for before, source, receipt, after, key in records(study, row):
            if receipt["status"] != "succeeded":
                require(receipt["status"] == "failed", "Unknown non-success in this sample")
                stats["other"] += 1
                continue
            check = verify_success(before, source, receipt, after, request_id=key, syntax=COMPACT)
            require(not check["later_references"], "Additional group-start samples needed")
            stats["verified"] += 1
            stats["reports"] += check["reports"]
            stats["waits"] += not check["reports"]
    keys = ("episodes", "verified", "reports", "waits", "other")
    require(tuple(stats[k] for k in keys) == COUNTS[study], f"{study} evidence coverage changed")
    return stats


def main():
    total = Counter()
    for name in COUNTS:
        counts = audit(name)
        print(name, dict(counts))
        total.update(counts)
    print(total["verified"], "consistent success receipts across", total["episodes"], "episodes,",
          total["other"], "unsuccessful receipts excluded")


if __name__ == "__main__":
    main()
