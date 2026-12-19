"""
The one rule for "fixed": the SAME test, really run, failing before and passing after (CRIT-5, owner 2026-12-19).

A count is never a proof: "1 failed before, 1 passed after" holds when the failing test was skipped, removed,
deselected or renamed while ANOTHER test passed. Every path that says fixed, reproduced or effective (the project
checks and their outcome, agentless' reproduction and named tests, the Arena's reproduction score, the Bug
Reproducer's replay, the red/green proof) asks this module, by each test's identity (its node id).

  outcomes(run)                 {test id: passed | failed | skipped} of a run, or None when the run did not name its
                                tests (then nothing about a single test is known). A run is an evidence RunRecord, a
                                copy_runs.CopyRun, or a run dict (passed_names / failing_names / skipped_names, the
                                counts passed / failed / errors telling whether an absent list means "none")
  names_in(output)              the same read from a printed run (pytest -v / -rA, unittest -v, go -v, cargo)
  fates(before, after, ...)     what became of each test that failed before:
      fixed           it ran after and passed: the ONLY fate that counts as fixed
      still_failing   it ran after and failed or errored
      skipped         collected after but skipped (or xfailed): it proves nothing
      deselected      the after run selected other tests (a narrower target)
      removed         the after run covered it and does not have it, and no new test appeared in its file
      renamed         the after run covered it and does not have it, while a test its file did not have before did
      missing         not in the after run, and the before run's tests are unknown (removed or renamed: not told)
      unknown         the after run did not name its tests: identity unknown, nothing proven
  proven(fates)                 at least one test fixed and every other one fixed too
  seen(name, outcomes)          the run named a test of that id or bare name
  summary(fates)                one line ("1 skipped after: tests/t.py::test_a"), "" when all fixed

Ids are compared after normalisation (separators, a leading "./"); a pytest parametrized id belongs to its function
("t.py::test_a" covers "t.py::test_a[1]"), a file's tests to the file ("t.py"), and a bare name to the ids ending
with it ("test_a" in "t.py::test_a"). A target covering several tests is fixed only when each of them passed.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

PASSED, FAILED, SKIPPED = "passed", "failed", "skipped"
FIXED, STILL_FAILING, SKIPPED_AFTER, DESELECTED, REMOVED, RENAMED, MISSING, UNKNOWN = (
    "fixed", "still_failing", "skipped", "deselected", "removed", "renamed", "missing", "unknown")
FATES = (FIXED, STILL_FAILING, SKIPPED_AFTER, DESELECTED, REMOVED, RENAMED, MISSING, UNKNOWN)
WORDS = {STILL_FAILING: "still failing after", SKIPPED_AFTER: "skipped after", DESELECTED: "not selected after",
         REMOVED: "removed after", RENAMED: "renamed after (another test appeared in its file)",
         MISSING: "not run after (removed or renamed)", UNKNOWN: "not identified after (the run did not name its tests)"}
SHOWN = 3
# Per-test lines of a printed run: pytest -v ("path::test PASSED [ 50%]") and -rA ("PASSED path::test"), unittest -v
# ("test_x (module.Class) ... ok"), go -v ("--- PASS: TestX"), cargo ("test a::b ... ok" / "ignored")
NAMED_LINE = re.compile(
    r"^(?P<verbose>[^\s\[]+::[^\s\[]+(?:\[.*?\])?) (?P<v_word>PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b"
    r"|^(?P<s_word>PASSED|FAILED|ERROR|XPASS) (?P<summary>[^\s\[]+::[^\s\[]+(?:\[.*?\])?)(?: - .*)?[ \t]*$"
    r"|^(?P<ut_test>\w+) \((?P<ut_where>[^)\s]+)\)(?: \([^\n]*\))? \.\.\. (?P<ut_word>ok|FAIL|ERROR|skipped)\b"
    r"|^[ \t]*--- (?P<go_word>PASS|FAIL|SKIP): (?P<go>\S+)"
    r"|^test (?P<cargo>\S.*?) \.\.\. (?P<cargo_word>ok|FAILED|ignored)\b", re.MULTILINE)
WORD_OUTCOME = {"PASSED": PASSED, "XPASS": PASSED, "ok": PASSED, "PASS": PASSED, "FAILED": FAILED, "FAIL": FAILED,
                "ERROR": FAILED, "SKIPPED": SKIPPED, "XFAIL": SKIPPED, "skipped": SKIPPED, "SKIP": SKIPPED,
                "ignored": SKIPPED}


def norm(test_id: Any) -> str:
    text = str(test_id or "").strip().replace("\\", "/")
    return text[2:] if text.startswith("./") else text


def names_in(output: str) -> dict[str, str]:
    """{test id: passed | failed | skipped} of the per-test lines printed by a run ({} when it printed none)."""
    found: dict[str, str] = {}
    for match in NAMED_LINE.finditer(output or ""):
        groups = match.groupdict()
        if groups["ut_test"]:
            test, where = groups["ut_test"], groups["ut_where"]
            name, word = (where if where.endswith("." + test) else f"{where}.{test}"), groups["ut_word"]
        else:
            name = groups["verbose"] or groups["summary"] or groups["go"] or groups["cargo"]
            word = groups["v_word"] or groups["s_word"] or groups["go_word"] or groups["cargo_word"]
        outcome = WORD_OUTCOME[word]
        key = norm(name)
        if found.get(key) != FAILED:                    # a failure printed twice (verbose + summary) stays a failure
            found[key] = outcome
    return found


def _listed(value: Any) -> list[str] | None:
    return [str(item) for item in value] if isinstance(value, (list, tuple, set)) else None


def outcomes(run: Any) -> dict[str, str] | None:
    """{test id: outcome} of a run, None when it ran tests without naming them (see the module docstring)."""
    if run is None:
        return None
    if isinstance(run, dict):
        passed, skipped = _listed(run.get("passed_names")), _listed(run.get("skipped_names"))
        failing = _listed(run.get("failing_names"))
        bad = int(run.get("failed") or 0) + int(run.get("errors") or 0)
        if passed is None and int(run.get("passed") or 0) == 0:
            passed = []
        if failing is None and bad == 0:
            failing = []
        if passed is None or failing is None:
            return None
        skipped = skipped or []
    else:
        passed, skipped = _listed(getattr(run, "passed", None)), _listed(getattr(run, "skipped", None)) or []
        failing = [*(_listed(getattr(run, "failed", None)) or []), *(_listed(getattr(run, "errored", None)) or [])]
        if passed is None:
            return None
        counts = getattr(run, "counts", None) or {}
        named = len(passed) + len(failing) + len(skipped)
        if not named and sum(int(counts.get(key) or 0) for key in ("passed", "failed", "errors")):
            return None                                 # counted, not named (a generic command)
    found = {norm(name): SKIPPED for name in skipped}
    found.update({norm(name): PASSED for name in passed})
    found.update({norm(name): FAILED for name in failing})
    return found


def failing_ids(run: Any) -> list[str] | None:
    """The ids of a run's failing / erroring tests, None when it does not name them."""
    found = outcomes(run)
    return None if found is None else [name for name, outcome in found.items() if outcome == FAILED]


def belongs(target: str, test_id: str) -> bool:
    """The test id is the target, one of its cases, one of its file's tests, or ends with its bare name."""
    target, test_id = norm(target), norm(test_id)
    if test_id == target or test_id.startswith((target + "[", target + "::")):     # a case, a file's tests
        return True
    return "::" not in target and "/" not in target and (test_id.endswith("::" + target) or
                                                         test_id.endswith("." + target) or
                                                         re.sub(r"\[.*\]$", "", test_id).endswith("::" + target))


def seen(name: str, found: dict[str, str] | None) -> bool:
    """The outcomes `found` (outcomes()) hold a test of that id or name."""
    target = norm(name)
    return any(belongs(target, test_id) for test_id in found or {})


def _file(test_id: str) -> str:
    return test_id.split("::", 1)[0] if "::" in test_id else ""


def _covered(test_id: str, selection: list[str]) -> bool:
    """The after run's selection covers the test ([] or "" = the whole suite)."""
    file = _file(test_id)
    for chosen in selection:
        chosen = norm(chosen).rstrip("/")
        if not chosen or chosen == "." or belongs(chosen, test_id):
            return True
        if file and (file == chosen or file.startswith(chosen + "/") or file == chosen.split("::", 1)[0]
                     and "::" not in chosen):
            return True
    return False


def fates(before_failing: Iterable[str] | None, after: Any, *, before: Any = None,
          selection: Iterable[str] | None = None) -> dict[str, list[str]]:
    """{fate: [test ids]} of each test that failed before (see the module docstring). before: the before run (its
    tests tell removed from renamed); selection: the after run's targets (None or [] = the whole suite)."""
    result: dict[str, list[str]] = {fate: [] for fate in FATES}
    targets = list(dict.fromkeys(norm(name) for name in before_failing or [] if norm(name)))
    now = outcomes(after)
    if now is None:
        result[UNKNOWN] = targets
        return result
    known_before = outcomes(before)
    chosen = [str(item) for item in selection or [] if str(item).strip()]
    for target in targets:
        matched = [outcome for test_id, outcome in now.items() if belongs(target, test_id)]
        if matched:
            fate = STILL_FAILING if FAILED in matched else SKIPPED_AFTER if SKIPPED in matched else FIXED
        elif chosen and not _covered(target, chosen):
            fate = DESELECTED
        elif known_before is None or not _file(target):
            fate = MISSING
        else:
            new = [test_id for test_id in now if _file(test_id) == _file(target) and test_id not in known_before]
            fate = RENAMED if new else REMOVED
        result[fate].append(target)
    return result


def proven(found: dict[str, list[str]] | None) -> bool:
    """At least one test fixed, and no test that failed before ended any other way."""
    return bool(found) and bool(found.get(FIXED)) and not any(found.get(fate) for fate in FATES if fate != FIXED)


def summary(found: dict[str, list[str]] | None) -> str:
    """"1 skipped after: t.py::test_a; ..." for each fate other than fixed ("" when there is none)."""
    parts = []
    for fate in FATES[1:]:
        names = (found or {}).get(fate) or []
        if names:
            shown = ", ".join(names[:SHOWN]) + (f" (+{len(names) - SHOWN})" if len(names) > SHOWN else "")
            parts.append(f"{len(names)} {WORDS[fate]}: {shown}")
    return "; ".join(parts)


def compact(found: dict[str, list[str]] | None) -> dict[str, list[str]]:
    """The fates that hold a test (what a record keeps)."""
    return {fate: list(names) for fate, names in (found or {}).items() if names}


__all__ = ["DESELECTED", "FATES", "FIXED", "MISSING", "REMOVED", "RENAMED", "SKIPPED_AFTER", "STILL_FAILING",
           "UNKNOWN", "belongs", "compact", "failing_ids", "fates", "names_in", "norm", "outcomes", "proven", "seen", "summary"]
