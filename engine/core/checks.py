"""
The "check" of a computed result, when no independent second computation exists.

A domain engine attaches {"method", ..., "agrees": bool} to a result when a second, independent method confirms it
(the tools then tell the model to say whether the check agrees, and flag a disagreement). A "check" that repeats
the same formula, or that reads back a value the computation itself imposed, can never disagree: it would make the
answer look verified when it is not. Such results carry unverified_check(reason) instead: the model is told the value
was not independently verified, and why.
"""

from __future__ import annotations

UNVERIFIED = "unverified"


def unverified_check(reason: str) -> dict:
    """The check of a result that has no independent verification (agrees is None: neither confirmed nor refuted)."""
    return {"status": UNVERIFIED, "agrees": None,
            "method": f"not independently verified: {reason}"}
