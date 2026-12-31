"""Normalize the storage conventions of live RUA comparisons without loading a simulator."""

from .report import HERE, read, require

PUSH = ("push", "hands", "layout")
MAZE = ("maze", "route", "hold", "finish")
SIGNS = ("junction", "selectors", "cue", "delayed", "approach")
PANELS = ("pressure", "panels", "timers", "paced", "signatures")
MEMORY = ("echo", "recall", "numbered", "lookup", "rows", "frames", "remap")
LEVER = PANELS+MEMORY
FETCH = ("fetch", "interaction", "refined")
SHARED = ("shared", "patterns", "bindings", "spelling", "prefixes", "updates", "reselect")
TABLETOP = ("table", "workbench", "transfer", "script", "references", "drafts", "access", "selection",
            "lessons", "filtering", *SHARED)
STUDIES = PUSH+MAZE+SIGNS+LEVER+FETCH+TABLETOP
# Reuse the individual trial scorers only. The additional studies have separate protocols
# and stay out of the registry and all summaries based on STUDIES.
ADDITIONAL = {"followup": "updates", "equivalent": "spelling", "effects": "updates", "delivery": "updates"}
CASE_STUDIES = STUDIES+tuple(ADDITIONAL)


def tabletop_tasks(study):
    require(study in TABLETOP, "Expected a tabletop comparison")
    return ("stop" if study == "updates" else "match", "stack", "swap")


def directory(study, root=HERE):
    require(study in CASE_STUDIES, "Unknown comparison")
    return root/("tabletop" if study in TABLETOP or study in ADDITIONAL else "contact")


def cases(study, root=HERE, *, development=False):
    """Yield the condition, device or task, language stratum, observation key and raw episode."""
    require(not development or study not in ("approach", *ADDITIONAL), f"No live development split for {study}")
    suffix = "-development" if development else ""
    for entry in read(directory(study, root)/f"{study}{suffix}.jsonl.gz"):
        if study in LEVER:
            for r in entry["rows"]:
                require(entry["robot"] == r["robot"], "Different lever robot")
                yield entry["name"], r["robot"], "", f'{r["seed"]}/{r["branch"]}', r
        else:
            r = entry.get("row", entry.get("record", entry))
            method = entry.get("condition", entry.get("method", r.get("guide")))
            name = r.get("robot", r.get("task"))
            lang = r.get("language", "")
            require(method and name, "Unknown operator trace")
            if study == "approach":
                guide, method = method.split("_", 1)
                require(guide == r["method"] and method in ("arrival", "heading"), "Unexpected controller group")
                name += "_"+guide
            key = f'{r["seed"]}/{r["variant"]}' if study in SIGNS else r["seed"]
            yield method, name, lang, key, r


def repetitions(study):
    if study in MEMORY:
        return 4
    if study in SIGNS or study in SHARED:
        return 3
    if study in PANELS:
        return 2
    return 1
