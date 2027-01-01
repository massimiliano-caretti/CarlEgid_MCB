"""
Acceptance and static checks of the safe-mode samples (agentless.py).

  named_tests(localization, request, root)   the failing tests the user named in the request ("tests/test_x.py::test_y
                                             fails, the test is right"): the ACCEPTANCE CRITERION of the fix. They run
                                             in every isolated copy; a patch that leaves one failing is at best PARTIAL
                                             and is never called validated (bench v2/11: "validated" with the named
                                             test still red)
  assertion_line(output)                     the failing assertion of a test output, quoted in the partial-fix note
  static_problems(changed, original_lint)    the SERIOUS lint findings the patch introduces (analysis/serious_lint.py,
                                             by identity against the original files), checked in a scratch folder
                                             BEFORE any isolated copy is made: an invalid sample costs no test run and
                                             is resampled once by the pipeline (bench v2/12: 4 of 4 samples invalid)
  select(candidates, baseline_failures, ...) the eligible patch (no failing test introduced: by name when both runs
                                             name their failures, arena.introduced_failures; else by count)
  summed(results, targets)                   the counts (and failing test names) of several runs added up
  must_pass(results, targets, failing)       the reproduction / named tests judged by identity (same_test.py): the
                                             same test failing before must run and pass after (CRIT-5)
  provable / proven / no_patch_note          agent.agentless_require_proof (on by default): no sampling without a test
                                             failing now (a kept reproduction, a named or a related test), and a patch
                                             applied only when such a test passes on it (2026-12-24 failure analysis:
                                             5 of 5 patches applied on v2/02 had none, were wrong and ended FALSE DONE)
"""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path

MAX_NAMED = 3
ASSERT_LINE = re.compile(r"^\s*E\s+(assert\b.*|AssertionError\b.*|\w+Error\b.*)$", re.MULTILINE)   # pytest "E   ..."
ANY_ASSERT = re.compile(r"^.*\bassert(ion)?\b.*$", re.MULTILINE | re.IGNORECASE)    # run_tests failure entries
ERROR_LINE = re.compile(r"^.*\b\w+(Error|Exception)\b.*$", re.MULTILINE)
LINE_CHARS = 200


def named_tests(localization, request_text: str, root: Path) -> list[str]:
    """Test ids named in the request whose file exists in the project (pytest ids keep their ::function part)."""
    found = list(getattr(localization, "failing_tests", None) or [])
    if not found:
        from engine.coding.analysis.localization.frames import failing_test_ids
        found = failing_test_ids(request_text or "")
    kept: list[str] = []
    for test_id in found:
        file = test_id.split("::", 1)[0]
        if "." in Path(file).name and (root / file).is_file() and test_id not in kept:
            kept.append(test_id)
    return kept[:MAX_NAMED]


def assertion_line(output: str) -> str:
    """The failing assertion (pytest "E   assert ..."), else the first line mentioning an assertion, else an error line."""
    text = output or ""
    for pattern in (ASSERT_LINE, ANY_ASSERT, ERROR_LINE):
        match = pattern.search(text)
        if match:
            return " ".join(match.group(0).strip().lstrip("E>").split())[:LINE_CHARS]
    return ""


async def static_problems(changed: dict[str, str], original_lint: dict[str, list[str]]) -> tuple[str, int]:
    """
    (problem, extra) for the patched files written to a scratch folder, against the critical diagnostics of the
    original files (original_lint: diagnose_file(limit=None) lines per path). problem = "<n> serious lint errors
    introduced: ..." when the patch adds a SERIOUS finding by identity (analysis/serious_lint.py; pre-existing ones
    and style never exclude; a file not checked on a side is not compared), else "". extra = the critical
    diagnostics added, by count (the candidate's lint_errors).
    """
    from engine.coding.analysis.diagnostics import diagnose_file
    from engine.coding.analysis.serious_lint import FileScan, introduced, introduced_reason, serious_from_diagnostics

    folder = Path(tempfile.mkdtemp(prefix="carlegid-safe-static-"))
    try:
        new, count = [], 0
        for path, text in changed.items():
            target = folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            found = await diagnose_file(target, limit=None)
            before = original_lint.get(path)
            count += max(0, len(found) - len(before or []))
            scan = serious_from_diagnostics(path, found)
            base = FileScan(scan.checked) if before is None else serious_from_diagnostics(path, before)
            if scan.checked and base.checked:
                new += introduced(base.findings, scan.findings) or []
        return introduced_reason(new), count
    finally:
        shutil.rmtree(folder, ignore_errors=True)


__all__ = ["named_tests", "assertion_line", "static_problems"]


def select(candidates: list, baseline_failures: int | None, require_named: bool = False,
           baseline_names: list[str] | None = None):
    """
    Eligibility first (as arena.eligibility_problem): no problem, the reproduction test not failing, and, when the
    related tests ran on the unchanged code, those tests run on the patch with no failing test introduced (by name
    when both runs name their failures, baseline_names; else no more failures than before). Then the best valid
    patch: passes the reproduction test, then the tests named in the request, fewer failing tests, majority, smaller
    diff. require_named: a patch that leaves a named test failing is not valid at all.
    """
    valid = [c for c in candidates if not c.problem and c.repro_passed is not False
             and (baseline_failures is None or (c.tests_ran and not _introduced(c, baseline_failures, baseline_names)[0]))
             and not (require_named and c.partial)]
    if not valid:
        return None
    return sorted(valid, key=lambda c: (c.repro_passed is not True, c.named_failures or 0, c.failures, -c.votes,
                                        c.diff_lines, c.number))[0]


def summed(results: dict[str, dict | None], targets: list[str]) -> dict | None:
    """Counts of several test runs added up (None when none of them ran)."""
    total: dict | None = None
    for target in targets:
        result = results.get(target)
        if result is None:
            continue
        total = total or {"passed": 0, "failed": 0, "errors": 0, "output": "", "failing_names": []}
        for key in ("passed", "failed", "errors"):
            total[key] += result[key]
        total["output"] = (total["output"] + "\n" + result["output"])[-4000:]
        names = [] if not (result["failed"] or result["errors"]) else result.get("failing_names")
        total["failing_names"] = None if names is None or total["failing_names"] is None else (
            total["failing_names"] + [name for name in names if name not in total["failing_names"]])
    return total


def must_pass(results: dict[str, dict | None], targets: list[str], failing_before: list[str] | None = None) -> dict:
    """The same-test fates (engine/coding/verification/same_test.py) of tests that must pass after the patch: for each
    target, the ids of it that failed before (failing_before; else the target itself) in the target's run after. A
    test skipped, removed, renamed or not identified there never counts as passing (CRIT-5)."""
    from engine.coding.verification import same_test

    merged: dict[str, list[str]] = {fate: [] for fate in same_test.FATES}
    for target in targets:
        wanted = [name for name in failing_before or [] if same_test.belongs(target, name)] or [target]
        for fate, names in same_test.fates(wanted, results.get(target), selection=[target]).items():
            merged[fate] += [name for name in names if name not in merged[fate]]
    return merged


def not_passing(fates: dict) -> int:
    """Tests of must_pass() known NOT to have run and passed after, other than a failure the counts already hold."""
    from engine.coding.verification import same_test
    return sum(len(fates.get(fate) or []) for fate in same_test.FATES
               if fate not in (same_test.FIXED, same_test.STILL_FAILING, same_test.UNKNOWN))


def _introduced(candidate, baseline_failures: int, baseline_names: list[str] | None) -> tuple[bool, list[str]]:
    from engine.coding.strategies.arena import introduced_failures
    return introduced_failures(candidate.failures, candidate.failing_names, baseline_failures, baseline_names)


def introduced_note(candidates: list, baseline_failures: int | None, baseline_names: list[str] | None) -> str:
    """Why no tested patch was valid on the related tests: the tests it broke, by name when known."""
    from engine.coding.strategies.arena import shown_names
    for candidate in candidates:
        if not candidate.problem and candidate.tests_ran and baseline_failures is not None:
            names = _introduced(candidate, baseline_failures, baseline_names)[1]
            if names:
                return f"failing tests introduced: {shown_names(names)}"
    return "more failing tests than before"


# agent.agentless_require_proof (docs/research/2026-12-24-coding-failure-analysis.md): the five patches the safe mode
# applied in the dev runs of 2026-12-23/24 (v2/02, every arm) had no reproduction test kept, no named test and no related
# test failing: "validated" meant only "breaks no passing test". All five were wrong (the agent then checked them, saw
# green tests and stopped: FALSE DONE), after 74-150 s of the 300 s budget.
NO_PROOF = "no test fails now (no reproduction test kept, no named or related test failing): no patch can be proven"
NO_PROOF_NOTE = (
    "[Safe mode: stopped before sampling] {why}, so nothing was changed. Fix the bug yourself: start with a test that "
    "fails for the reported reason, then the code it points to (the localization above is a hint, not the answer).")


def proof_wanted(settings) -> bool:
    """agent.agentless_require_proof (on by default since 2026-12-25; YAML bare on accepted)."""
    value = getattr(settings, "agentless_require_proof", False)
    return value is True or str(value).strip().lower() in ("on", "true", "yes")


def provable(repro_path: str, named: list[str], baseline_failures: int | None) -> bool:
    """A test that fails now and can prove a patch: the kept reproduction, a named failing test, a failing related one."""
    return bool(repro_path or named or baseline_failures)


def proven(candidate, repro_path: str, named: list[str], baseline_failures: int | None) -> bool:
    """The chosen patch makes a test that failed before pass (select() already keeps no patch failing the reproduction
    or introducing a failure)."""
    if repro_path and candidate.repro_passed is not False:
        return True
    if named and candidate.named_failures == 0 and candidate.named_proven:
        return True
    return bool(baseline_failures) and candidate.tests_ran and candidate.failures < baseline_failures


def no_patch_note(template: str, result) -> str:
    """The note of a safe mode that applied nothing: the stop before sampling has its own words."""
    if result.reason == NO_PROOF and not result.candidates:
        return NO_PROOF_NOTE.format(why=NO_PROOF[:1].upper() + NO_PROOF[1:])
    return template.format(samples=len(result.candidates), why=result.reason or "none valid")
