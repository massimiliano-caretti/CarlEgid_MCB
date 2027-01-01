"""
What a failing test of the turn means (session.py _analyse), and the failure text the model gets with it.

  pre_existing   failing in the baseline too: reported, not blocking
  new_test       a test added or changed in THIS turn (redgreen.changed_test_targets). Before any source edit of the
                 turn it fails as expected: acceptance tests written first are red until the behaviour exists
                 ("acceptance pending", not blocking). After the first source edit it is "not yet green": not blocking
                 after an edit batch, blocking at the final check. Never "regression": calling it one pushed models
                 to weaken their own acceptance tests to match the code (bench v2/04).
  regression     passing in the baseline (or covered by it) and failing now: blocking
  unknown        not covered by the baseline: session.py checks it on the original sources when it can
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable

from engine.coding.verification import findings as F
from engine.coding.verification.evidence import ERROR, FAILED
from engine.coding.verification.impact import is_test_file
from engine.coding.verification.redgreen import target_matches

PRE_EXISTING, NEW_TEST, REGRESSION, UNKNOWN = "pre_existing", "new_test", "regression", "unknown"
DETAILS_LIMIT = 2200
TAP_BLOCK = re.compile(r"^\s*(?:duration_ms|failureType):", re.MULTILINE)      # keys of a node --test failure


def classify(test_id: str, baseline: dict[str, Any] | None, new_tests: set[str], framework: str,
             item_of: Callable[[str], str]) -> str:
    """Class of one failing test id (see the module docstring); item_of: the selectable item a test id belongs to."""
    baseline = baseline or {}
    if baseline.get("statuses", {}).get(test_id) in (FAILED, ERROR):
        return PRE_EXISTING
    if any(target_matches(target, test_id, framework) for target in new_tests):
        return NEW_TEST
    if baseline and (baseline.get("full") or item_of(test_id) in set(baseline.get("items", []))):
        return REGRESSION
    return UNKNOWN


def new_test_finding(test_ids: list[str], details: str, phase: str, sources_changed: bool,
                     pins_current: bool = False) -> F.Finding:
    """The finding for the turn's own tests that fail: acceptance pending before any source edit, else not yet green.
    pins_current (test_evidence.mark_pinned: a request whose tests must pass on the current code): no source will change,
    so a failing new test is a wrong expectation - not yet green, with the advice to fix the test."""
    if pins_current:
        return F.not_yet_green(test_ids, details, final=phase == "final", advice=F.PINS_CURRENT_ADVICE)
    if not sources_changed:
        return F.acceptance_pending(test_ids, details)
    return F.not_yet_green(test_ids, details, final=phase == "final")


def _legible(text: str) -> str:
    """A node TAP block without its timing, type and internal stack; any other text as it is."""
    if not TAP_BLOCK.search(text):
        return text
    from engine.coding.assist.test_evidence.failures import legible_block

    return legible_block(text) or text


def together_note(test_ids: list[str]) -> str:
    """The line for tests that pass alone and fail with the others ("" for none)."""
    if not test_ids:
        return ""
    return (f"{', '.join(test_ids[:4])}: passes when run alone and fails again with the other tests. State shared "
            "between tests is the usual cause (a mutable default argument, a module or class variable, a cache, a file "
            "left behind).\n")


def failure_details(failure_texts: dict[str, str], test_ids: list[str], limit: int = DETAILS_LIMIT) -> str:
    """The failure texts of the tests, one block each, cut at `limit` characters."""
    blocks, used = [], 0
    for test_id in test_ids:
        text = _legible(failure_texts.get(test_id) or "").strip()
        block = f"{test_id}:\n{text}" if text else test_id
        if used + len(block) > limit:
            blocks.append(f"... and {len(test_ids) - len(blocks)} more")
            break
        blocks.append(block)
        used += len(block)
    return "\n".join(blocks)


def _own_modules(root: Path, changed: list[str], failure_texts: dict[str, str], classes: dict, request: str) -> dict:
    """The classes with a "package not installed" that is a module of the project (deleted, moved, not written yet)."""
    from engine.coding.assist.own_modules import find
    from engine.coding.verification.failure_classes import DEPENDENCY, IMPORT, FailureClass, _last_frame

    looked_up: dict[tuple[str, str], Any] = {}
    for test_id, cls in classes.items():
        if cls.kind != DEPENDENCY:
            continue
        key = (cls.detail, _last_frame(failure_texts.get(test_id) or ""))
        if key not in looked_up:
            looked_up[key] = find(key[0], root, importer=key[1], text=request, changed=changed)
        if looked_up[key] is not None:
            classes[test_id] = FailureClass(IMPORT, looked_up[key].fact())
    return classes


def classified_details(root: Path, changed: list[str], failure_texts: dict[str, str], test_ids: list[str],
                       request: str = "") -> str:
    """The failure details with their deterministic classes in front (failure_classes.py): what to do about each."""
    from engine.coding.verification.failure_classes import classification_note, classify_failures, project_modules

    details = failure_details(failure_texts, test_ids)
    try:
        changed_tests = {path for path in changed if is_test_file(path)}
        classes = classify_failures({test_id: failure_texts.get(test_id) or "" for test_id in test_ids},
                                    modules=project_modules(root), changed_tests=changed_tests)
        note = classification_note(_own_modules(root, changed, failure_texts, classes, request))
    except Exception:                                   # a help for the model: never breaks the verification
        return details
    return f"{note}\n{details}" if note else details


__all__ = ["PRE_EXISTING", "NEW_TEST", "REGRESSION", "UNKNOWN", "classify", "new_test_finding", "failure_details",
           "classified_details", "together_note"]
