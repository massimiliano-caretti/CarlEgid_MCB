"""
The lab's sets kept apart (EV-9, EV26-23): every conquered case belongs to one set.

  development   a case the developer works on and looks at freely
  regression    a case that must keep passing (seen); the DEFAULT of a case without a set, so every case written before
                EV-9 keeps its meaning (a previous version ignores the field)
  unseen        a held-out case: never shown to the development tooling. Its content (title, request, note, errors, the
                chat it came from) is left out of the lab's routes, the gate's report and printouts, SG-4's case lists,
                and the A/B verdict; SG-4's suite run skips it. Only the release gate and the A/B run it, and an A/B
                "keep" needs no unseen case worse or lost (ab.py)

The set is the case's "set" field: in a scripted case's file (scripted.py) and in a pinned case's line of
data/replay/<user>/cases.jsonl (SG-4's pin, the lab's offers). Pure functions; nothing here reads a file.
"""

from __future__ import annotations

from typing import Any

DEVELOPMENT, REGRESSION, UNSEEN = "development", "regression", "unseen"
SETS = (DEVELOPMENT, REGRESSION, UNSEEN)
DEFAULT = REGRESSION
# The fields of a listed row that carry a case's content: emptied for an unseen case (its id, set and results stay)
CONTENT_FIELDS = ("title", "note", "request", "error", "detail", "conversation_id", "message_id")


def set_of(case: dict[str, Any] | None) -> str:
    """The case's set (DEFAULT when it has none or an unknown one)."""
    value = (case or {}).get("set")
    return value if value in SETS else DEFAULT


def is_unseen(case: dict[str, Any] | None) -> bool:
    return set_of(case) == UNSEEN


def redacted(row: dict[str, Any], case_set: str | None = None) -> dict[str, Any]:
    """The row as the tooling lists it: with its set, and without its content when the case is unseen ("hidden")."""
    found = case_set if case_set in SETS else set_of(row)
    if found != UNSEEN:
        return {**row, "set": found}
    return {**{k: (None if k in ("conversation_id", "message_id") else "") if k in CONTENT_FIELDS else v
               for k, v in row.items()}, "set": UNSEEN, "hidden": True}


def counts(cases: list[dict[str, Any]]) -> dict[str, int]:
    """How many cases of each set."""
    found = dict.fromkeys(SETS, 0)
    for case in cases:
        found[set_of(case)] += 1
    return found
