"""
The other test suites of a project with several languages.

A session runs ONE framework, the first detect() finds. In a repository with a Python backend and a JS frontend the
other language was never run: a broken calc.py ended the turn with "passed" because the green suite was node's. Here,
at the final check, every changed file the session's framework does not own is given to the suite of its language:
the nearest folder above it with tests of that language.

  verify_other_suites(session, report, framework, copy_provider) -> bool
        runs those suites; findings and runs go to the report and to the evidence (ids "<folder>: <test>"). True when
        every changed code file has a suite that ran. Without a suite: "Not verified", never "passed".

There is no baseline of these suites: a failing test is run on the original sources (the isolated copy of the
red/green proof), so a failure older than the turn is not blamed on it. Projects of one language: nothing runs here.
"""

from __future__ import annotations

import asyncio
import shlex
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.coding.verification import classification as C
from engine.coding.verification import findings as F
from engine.coding.verification.evidence import ERROR, FAILED, PASSED, RunRecord
from engine.coding.verification.frameworks import Framework, RunOutcome, parse_outcome, plan_run
from engine.coding.verification.frameworks.detection import detect_language
from engine.coding.verification.impact import JS_SUFFIXES, Selection, count_test_files, is_test_file, select_tests
from engine.coding.verification.redgreen import changed_test_targets, target_matches
from engine.coding.verification.session_report import MIN_RUN_S, SMALL_SUITE_FILES, STANDARD, THOROUGH, VerificationReport
from engine.core.i18n import msg

LANGUAGE_OF = {".py": "python", ".go": "go", ".rs": "rust", **{suffix: "js" for suffix in JS_SUFFIXES}}
FRAMEWORK_LANGUAGE = {"pytest": "python", "unittest": "python", "go": "go", "cargo": "rust",
                      **{name: "js" for name in ("node", "jest", "vitest", "npm", "jsworkspace", "deno", "bun")}}
OWNS_ALL = {"command", "make", "bazel", "container"}      # a command of the project: what it covers is its own business
RUNNER_WORDS = {"python": ("pytest", "unittest", "tox", "nox"), "go": ("go test",), "rust": ("cargo",)}
MANIFESTS = {"python": ("pyproject.toml", "setup.py", "setup.cfg", "pytest.ini", "tox.ini"), "js": ("package.json",),
             "go": ("go.mod", "go.work"), "rust": ("Cargo.toml",)}
CopyProvider = Callable[[], Awaitable[tuple[Path | None, str]]]


@dataclass
class Suite:
    framework: Framework
    folder: str                                           # relative to the project ("" = its root)
    changed: list[str] = field(default_factory=list)      # relative to the project

    def inside(self, relative: str) -> str:
        return relative[len(self.folder) + 1:] if self.folder else relative

    def label(self, test_id: str) -> str:
        return f"{self.folder or self.framework.name}: {test_id}"


def owns(framework: Framework | None, language: str) -> bool:
    """The session's own framework tests files of this language."""
    if framework is None:
        return False
    if framework.name in OWNS_ALL or FRAMEWORK_LANGUAGE.get(framework.name) == language:
        return True
    script = str(framework.extra.get("script") or "")     # "test": "pytest && node --test"
    return any(word in script for word in RUNNER_WORDS.get(language, ()))


def find_suite(root: Path, relative: str, language: str, python: str) -> tuple[Framework, str] | None:
    """(framework, folder) of the nearest suite above the file; a folder with a manifest comes before a bare one."""
    bare = None
    folder = Path(relative).parent
    while True:
        here = root / folder
        if here.is_dir() and (framework := detect_language(here, language, python)) is not None:
            found = framework, "" if folder == Path(".") else folder.as_posix()
            if any((here / name).is_file() for name in MANIFESTS[language]):
                return found
            bare = bare or found
        if folder == Path("."):
            return bare
        folder = folder.parent


def split(root: Path, changed: list[str], framework: Framework | None, python: str) -> tuple[list[Suite], list[str]]:
    """(suites of the changed files the session's framework does not own, the changed files without any suite)."""
    suites: dict[tuple[str, str], Suite] = {}
    without: list[str] = []
    for relative in changed:
        language = LANGUAGE_OF.get(Path(relative).suffix.lower())
        if language is None or owns(framework, language):
            continue
        found = find_suite(root, relative, language, python)
        if found is None:
            if (root / relative).is_file():               # a deleted file has nothing left to verify
                without.append(relative)
            continue
        suites.setdefault((language, found[1]), Suite(*found)).changed.append(relative)
    return list(suites.values()), without


async def _run(session: Any, suite: Suite, *, selection: Selection | None = None, test_ids: list[str] | None = None,
               copy: Path | None = None) -> tuple[RunRecord, RunOutcome] | None:
    """One run of the suite in the project, or in the copy with the original sources."""
    framework = suite.framework
    cwd = (copy or session.root) / suite.folder
    session._run_counter += 1
    artifacts = session.work_dir / "artifacts" / str(session._run_counter)
    planned = await asyncio.to_thread(plan_run, framework, cwd, artifacts, files=selection.files if selection else None,
                                      packages=selection.packages if selection else None, test_ids=test_ids)
    timeout = session.budget.allowance("final")
    if planned is None or timeout < MIN_RUN_S:
        return None
    environment = dict(planned.env)
    if copy is not None and framework.name == "cargo":
        environment["CARGO_TARGET_DIR"] = str(framework.root / "target")
    started = time.monotonic()
    try:
        code, output = await session.executor(planned.command, cwd, timeout, environment)
    finally:
        elapsed = time.monotonic() - started
        session.budget.charge("final", elapsed)
    outcome = parse_outcome(framework, code, output, planned.report_file, cwd)
    chosen = test_ids or (selection.items() if selection else [])
    record = RunRecord(
        kind="test", source="other_suite", command=shlex.join(planned.command), framework=framework.name,
        selection=[suite.label(item) for item in chosen] or [suite.label("all")],
        passed=[suite.label(i) for i in outcome.ids(PASSED)], failed=[suite.label(i) for i in outcome.ids(FAILED)],
        errored=[suite.label(i) for i in outcome.ids(ERROR)], skipped=[suite.label(i) for i in outcome.ids("skipped")],
        duration_s=round(elapsed, 3), exit_code=code, timed_out=code == -1 and "Timed out" in output,
        changed_files=list(suite.changed), edit_generation=session.generation, in_copy=copy is not None)
    session.evidence.record(record)
    if session.command_watch.table is not None and copy is None:
        await asyncio.to_thread(session.command_watch.absorb)
    return record, outcome


def _new_tests(session: Any, suite: Suite) -> set[str]:
    """The tests of the suite written or changed in this turn."""
    found: set[str] = set()
    originals = session.originals()
    for relative in suite.changed:
        path = session.root / relative
        if not is_test_file(relative) or not path.is_file():
            continue
        inside = suite.inside(relative)
        folder = Path(inside).parent.as_posix()
        found.update(changed_test_targets(suite.framework.name, inside, originals.get(path.resolve()),
                                          path.read_text(encoding="utf-8", errors="replace"),
                                          "." if folder == "." else f"./{folder}") or [])
    return found


async def _original_verdicts(session: Any, suite: Suite, test_ids: list[str], copy_provider: CopyProvider) -> dict[str, str]:
    """test id -> its outcome on the original sources ({} when they cannot be run there)."""
    named = [i for i in test_ids if not i.startswith(("[", "?"))]
    if not named or session.level not in (STANDARD, THOROUGH):
        return {}
    copy, _ = await copy_provider()
    if copy is None or not (copy / suite.folder).is_dir():
        return {}
    from engine.coding.workspace.worktrees import WorktreeManager
    await asyncio.to_thread(WorktreeManager._link_environments, suite.framework.root, copy / suite.folder)
    per_test = suite.framework.per_test_ids
    ran = await _run(session, suite, test_ids=named if per_test else None, copy=copy)
    return dict(ran[1].statuses) if ran is not None and not ran[0].timed_out else {}


async def _verify(session: Any, report: VerificationReport, suite: Suite, copy_provider: CopyProvider) -> bool:
    framework, name = suite.framework, suite.folder or suite.framework.name
    inside = [suite.inside(relative) for relative in suite.changed]
    selection = await asyncio.to_thread(select_tests, framework.root, inside, framework.name, framework.go_module, framework)
    small = await asyncio.to_thread(count_test_files, framework.root, framework.name) <= SMALL_SUITE_FILES
    whole = selection.full or selection.empty or small
    chosen = None if whole else selection
    await session._status(msg("Verification: running the tests related to the changes ({count} items)",
                              count=len(chosen.items()) if chosen else len(suite.changed)))
    ran = await _run(session, suite, selection=chosen)
    if ran is None or ran[0].timed_out or ran[0].no_tests:
        reason = ("no time left in the verification budget" if ran is None
                  else "the tests did not finish in time" if ran[0].timed_out else "the run executed no tests")
        report.findings.append(F.not_run(f"{reason} for {', '.join(suite.changed[:4])}", f"tests of {name}"))
        return False
    record, outcome = ran
    report.records.append(record)
    failing = [*outcome.ids(FAILED), *outcome.ids(ERROR)]
    if not failing:
        return True
    texts = dict(outcome.failures)
    again = await _run(session, suite, selection=chosen)       # the same tests once more: a random failure is not a regression
    flaky: list[str] = []
    if again is not None and not again[0].timed_out:
        report.records.append(again[0])
        flaky = [i for i in failing if again[1].statuses.get(i) == PASSED]
        failing = [i for i in failing if i not in flaky]
    targets = _new_tests(session, suite)
    own = [i for i in failing if any(target_matches(target, i, framework.name) for target in targets)]
    others = [i for i in failing if i not in own]
    original = await _original_verdicts(session, suite, others, copy_provider) if others else {}
    # only a FAILURE on the original code proves it was there before: an error may come from the copy itself
    before = [i for i in others if original.get(i) == FAILED]
    regressions = [i for i in others if i not in before]
    labels = {i: suite.label(i) for i in [*failing, *flaky]}
    detail = {labels[i]: texts.get(i, "") for i in failing}
    if regressions:
        confirmed = all(original.get(i) == PASSED for i in regressions)
        text = C.failure_details(detail, [labels[i] for i in regressions])
        if not confirmed:
            text = "These tests could not be run on the original code: they may have been failing before too.\n" + text
        report.findings.append(F.regression([labels[i] for i in regressions], text, confirmed=confirmed))
    if own:
        ids = [labels[i] for i in own]
        report.findings.append(C.new_test_finding(ids, C.failure_details(detail, ids), "final", True))
    if before:
        session.evidence.baseline_failures.update(labels[i] for i in before)
        report.findings.append(F.pre_existing([labels[i] for i in before]))
    if flaky:
        report.findings.append(F.flaky([labels[i] for i in flaky]))
    return True


async def verify_other_suites(session: Any, report: VerificationReport, framework: Framework | None,
                              copy_provider: CopyProvider) -> bool:
    changed = [relative for relative in session.changed if Path(relative).suffix.lower() in LANGUAGE_OF]
    if not changed:
        return False
    suites, without = await asyncio.to_thread(split, session.root, changed, framework, session.python)
    done = [await _verify(session, report, suite, copy_provider) for suite in suites]
    if without and framework is not None:                 # with no framework at all the session says it itself
        report.findings.append(F.not_run(f"no tests recognised for {', '.join(without[:4])}", "tests"))
    return bool(done) and all(done) and not without


__all__ = ["Suite", "find_suite", "owns", "split", "verify_other_suites"]
