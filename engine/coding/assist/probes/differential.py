"""
Old vs new behaviour of a changed function on the same inputs (differential probe).

The probe script runs every input on the version before the turn and twice on the current one. Inputs whose
outcome differs (another return value, another exception type, a timeout) are listed old -> new: this is
INFORMATION for the model, never an error (a bug fix changes behaviour on purpose), phrased as "behaviour changes
of this turn: confirm each is intended". Not compared: inputs where the current version is not deterministic (two
runs differ: random, clocks, hash order), inputs the old version could not even be called with (the signature
changed), inputs that could not be built.
"""

from __future__ import annotations

import logging

from engine.coding.assist.probes.report import BEHAVIOUR_CHANGE, INFO, ProbeFinding

logger = logging.getLogger(__name__)

DEFAULT_MAX_ITEMS = 4
VALUE_CHARS = 60


def same(a: dict | None, b: dict | None) -> bool:
    """Same observable behaviour: equal repr (fingerprint) / same exception type / both timed out."""
    if not a or not b or a.get("s") != b.get("s"):
        return False
    if a["s"] == "ret":
        return a.get("h") == b.get("h")
    if a["s"] == "exc":
        return a.get("e") == b.get("e")
    return True


def describe(outcome: dict) -> str:
    status = outcome.get("s")
    if status == "ret":
        text = outcome.get("r") or ""
        return text if len(text) <= VALUE_CHARS else text[:VALUE_CHARS - 1] + "…"
    if status == "exc":
        return f"raises {outcome.get('e')}"
    if status == "timeout":
        return "no return (timeout)"
    return "?"


def behaviour_changes(target: dict, result: dict, max_items: int = DEFAULT_MAX_ITEMS) -> tuple[list[ProbeFinding], str]:
    """(findings, one-line summary): at most one finding per function, listing up to max_items inputs."""
    if result.get("old_import_error"):
        return [], f"differential: previous version not importable ({result['old_import_error'][:80]})"
    cases = target.get("cases") or []
    compared, unstable, changes = 0, 0, []
    for entry in result.get("cases") or []:
        old, new, again = entry.get("old"), entry.get("new"), entry.get("new2")
        if not old or not new or not again or "skip" in (old.get("s"), new.get("s")):
            continue
        if old.get("s") == "exc" and old.get("origin") == "call":
            continue                                          # the old version takes other arguments
        if not same(new, again):
            unstable += 1
            continue
        compared += 1
        if not same(old, new) and entry["i"] < len(cases):
            changes.append(f"{cases[entry['i']]['label']}: {describe(old)} -> {describe(new)}")
    if not compared:
        return [], "differential: nothing comparable" + (f" ({unstable} non-deterministic)" if unstable else "")
    summary = f"differential: {len(changes)} of {compared} inputs changed behaviour"
    if unstable:
        summary += f", {unstable} non-deterministic (not compared)"
    if not changes:
        return [], summary
    shown = "; ".join(changes[:max_items]) + (f"; +{len(changes) - max_items} more" if len(changes) > max_items else "")
    text = f"{target['id']} ({len(changes)} of {compared} inputs): {shown}"
    return [ProbeFinding(BEHAVIOUR_CHANGE, INFO, target["id"], text, count=len(changes))], summary
