"""
Final verification of the verification session: impact and full-suite runs at the end of the turn, the seed of
the next baseline, the red/green proof on the original copy and the coverage of the changed lines (a mixin of
VerificationSession).
"""

from __future__ import annotations

import asyncio
import shutil
import time
from pathlib import Path
from typing import Any

from engine.coding.verification import findings as F
from engine.coding.verification.coverage import changed_lines, coverage_tool, uncovered_changed_lines
from engine.coding.verification.evidence import ERROR, FAILED, PASSED, RunRecord
from engine.coding.verification.frameworks import Framework, python_env
from engine.coding.verification.history import content_hash
from engine.coding.verification.impact import count_test_files
from engine.coding.verification.integrity_guard import asks_to_change_tests, details_text, turn_problems
from engine.coding.verification.other_suites import verify_other_suites
from engine.coding.verification.redgreen import (TurnChanges, WorktreeError, build_original_copy, changed_test_targets,
                                                 negative_case, python_probe_module, target_matches, wrong_red)
from engine.core.i18n import msg
from engine.coding.verification.session_report import (
    LIGHT, MIN_RUN_S, STANDARD, TEST_DIR_NAMES, THOROUGH,
    VerificationReport, logger
)


def effective_ids(target: str, reds: list[str], status: dict[str, str], framework: str) -> list[str]:
    """The ids of `target` red in the original copy that ran and PASSED in the project (status: the evidence log's
    latest status per id): a case skipped in the project proves nothing, the same test must be green (CRIT-5)."""
    from engine.coding.verification import same_test

    now = {i: state for i, state in status.items() if target_matches(target, i, framework)}
    run = {"passed_names": [i for i, state in now.items() if state == PASSED],
           "failing_names": [i for i, state in now.items() if state in (FAILED, ERROR)],
           "skipped_names": [i for i, state in now.items() if state not in (PASSED, FAILED, ERROR)]}
    return same_test.fates(reds, run)[same_test.FIXED]


def _merge_first(report: VerificationReport, first: VerificationReport) -> None:
    """`first`'s findings, runs, skipped reasons and proofs put before `report`'s (the order of a sequential run)."""
    report.findings[:0] = first.findings
    report.records[:0] = first.records
    report.skipped[:0] = [reason for reason in first.skipped if reason not in report.skipped]
    report.proofs[:0] = first.proofs


class FinalMixin:
    """The final verification of the turn: final runs, red/green proof, coverage."""

    # ------------------------------------------------------------------ #
    # Final verification
    # ------------------------------------------------------------------ #

    async def finalize(self) -> VerificationReport | None:
        """
        End of the turn: impact tests (reused when fresh), flaky re-runs, classification, red/green proof of the new
        tests, the full suite when it fits (always at "thorough"), changed-lines coverage ("thorough").
        None when nothing changed since the last final verification.
        """
        if not self.enabled or self.generation == 0:
            return None
        if self.final_generation == self.generation:
            return self.last_report
        report = VerificationReport("final")
        started = time.monotonic()
        self.final_generation = self.generation
        # static, security and test-integrity checks read the files only: with agent.verification_parallel_final they
        # run beside the framework detection and the related tests (never beside a copy of the project being made),
        # their findings first in the report as before
        checks = VerificationReport("final")
        pending = asyncio.ensure_future(self._final_checks(checks)) if self.parallel_final else None
        if pending is None:
            await self._final_checks(report)
        copy_holder: dict[str, Any] = {}
        changes = self.turn_changes()

        async def copy_provider() -> tuple[Path | None, str]:
            if "path" not in copy_holder:
                if pending is not None and not pending.done():
                    await pending                    # the static tools may write in the project: never beside a copy
                copy_holder["path"], copy_holder["reason"] = await self._original_copy(changes)
            return copy_holder["path"], copy_holder["reason"]

        try:
            try:
                framework = await self.framework()
                seen = await self._final_impact(report, framework, copy_provider) if framework is not None else set()
            except BaseException:
                if pending is not None:
                    pending.cancel()
                raise
            if pending is not None:                  # before any copy of the project is made (red/green, full suite)
                await pending
                _merge_first(report, checks)
            others = await verify_other_suites(self, report, framework, copy_provider)
            if framework is None:
                if not others:
                    report.findings.append(F.not_run(self._no_framework, "tests"))
                await self._final_app_check(report)
                await self._final_visual_check(report, tests_ran=others)
                return self._finish(report, started)
            if self.level in (STANDARD, THOROUGH):
                await self._red_green(report, framework, changes, copy_provider)
            if self.level != LIGHT:
                await self._final_full_suite(report, framework, seen, copy_provider)
            if self.level == THOROUGH:
                await self._final_mutation(report, framework, changes)
            elif (self.level == STANDARD and self.mutation_on_new_tests and changes.tests
                  and (self.mutation_wanted is None or self.mutation_wanted(self.request_text))):
                # the turn added or changed tests: a cheap sample tells the model what they do not catch
                await self._final_mutation(report, framework, changes, self.mutation_standard_mutants,
                                           self.mutation_standard_max_s)
        finally:
            if copy_holder.get("path") is not None:
                shutil.rmtree(copy_holder["path"], ignore_errors=True)
        await self._final_app_check(report)
        await self._final_visual_check(report)
        for reason in report.skipped:
            self.evidence.note_skipped(reason)
        await self._seed_next_baseline(framework)
        return self._finish(report, started)

    async def _final_checks(self, report: VerificationReport) -> None:
        """The checks of the final code that run no test: static, security, test integrity (in this order)."""
        await self._final_static(report)
        await self._final_security(report)
        await self._final_test_integrity(report)

    async def _seed_next_baseline(self, framework: Framework) -> None:
        """
        The tests run on the final code are the baseline of the next turn: stored under the content hash of the
        project now, so the next turn does not run them again if nothing else changed in between.
        """
        fresh = [r for r in self.evidence.fresh_runs() if r.source in ("impact", "final", "full", "run_tests")
                 and not r.timed_out and r.framework == framework.name and (r.passed or r.failing())]
        if not fresh or not framework.per_test_ids:
            return
        statuses = self.evidence.latest_status()
        items = sorted({item for r in fresh for item in r.selection})
        full = any(r.full_suite for r in fresh)
        try:
            digest = await asyncio.to_thread(content_hash, self.root)
        except OSError:
            return
        self.history.store_baseline(digest, framework.name, statuses, [] if full else items, full,
                                    {i: self._failure_texts.get(i, "") for i, s in statuses.items() if s in (FAILED, ERROR)})
        await self.history.save_async()

    def _fresh_record(self, items: list[str], full: bool) -> RunRecord | None:
        """A test run made after the last edit that covers the items (or the whole suite)."""
        for record in reversed(self.evidence.fresh_runs()):
            if record.timed_out or record.source in ("flaky_rerun", "group_rerun", "redgreen", "original_check"):
                continue
            if record.full_suite:
                return record
            if not full and items and set(items) <= set(record.selection):
                return record
        return None

    async def _final_impact(self, report: VerificationReport, framework: Framework, copy_provider) -> set[str]:
        selection = await self._selection_for(list(self.changed))
        coverage = await asyncio.to_thread(coverage_tool, framework) if self.level == THOROUGH else ""
        record, coverage_file = None, None
        if selection.empty:
            report.skipped.append(f"no tests related to the changed files ({', '.join(self.changed[:4])})")
            return set()
        fresh = None if coverage else self._fresh_record(selection.items(), selection.full)
        if fresh is not None:
            record = fresh
        else:
            await self._status(msg("Verification: running the tests related to the changes ({count} items)",
                                   count=len(selection.items()) or 1))
            ran = await self._run("final", "final", files=selection.files, packages=selection.packages,
                                  full=selection.full, coverage=coverage)
            if ran is None:
                report.findings.append(F.not_run("no time left in the verification budget", "related tests"))
                return set()
            record, _, coverage_file = ran
            report.records.append(record)
        await self._analyse(record, report, "final", allow_copy=self.level in (STANDARD, THOROUGH),
                            copy_provider=copy_provider)
        if coverage and coverage_file is not None:
            self._coverage_findings(report, coverage, coverage_file)
        return set(record.failing()) | set(record.passed)

    async def _final_full_suite(self, report: VerificationReport, framework: Framework, seen: set[str],
                                copy_provider) -> None:
        last = self._fresh_record([], True)
        if last is not None:
            if last not in report.records:
                await self._analyse(last, report, "final", allow_copy=True, already=self._reported_ids(report),
                                    copy_provider=copy_provider)
            return
        remaining = self.budget.allowance("final")
        test_files = await asyncio.to_thread(count_test_files, self.root, framework.name)
        if framework.name in ("pytest", "unittest", "node", "jest", "vitest") and any(
                r.source == "final" and len(r.selection) >= test_files and not r.timed_out for r in report.records):
            return                                   # the related tests were already every test file of the project
        estimate = self.history.estimate_full(framework.name, test_files)
        if estimate is None:
            measured = [r for r in report.records if r.source == "final" and r.selection]
            if measured:
                per_item = measured[-1].duration_s / max(1, len(measured[-1].selection))
                estimate = per_item * test_files
        gated = self.heavy_gate("full_suite", estimate) if self.heavy_gate is not None and self.level == THOROUGH else ""
        if gated:
            report.findings.append(F.not_run(f"the full test suite was not run ({gated})", "full suite"))
            return
        if self.level == STANDARD and (estimate is None or estimate > remaining):
            text = (f"estimated {estimate:.0f} s, remaining budget {remaining:.0f} s" if estimate is not None
                    else f"duration unknown, remaining budget {remaining:.0f} s")
            report.findings.append(F.not_run(f"the full test suite was not run ({text})", "full suite"))
            return
        if remaining < MIN_RUN_S:
            report.findings.append(F.not_run("no time left in the verification budget", "full suite"))
            return
        await self._status(msg("Verification: running the full test suite"))
        ran = await self._run("final", "full", full=True)
        if ran is None:
            report.findings.append(F.not_run("no time left in the verification budget", "full suite"))
            return
        record = ran[0]
        report.records.append(record)
        await self._analyse(record, report, "final", allow_copy=True, already=self._reported_ids(report),
                            copy_provider=copy_provider)

    @staticmethod
    def _reported_ids(report: VerificationReport) -> set[str]:
        return {i for f in report.findings for i in f.test_ids}

    # ------------------------------------------------------------------ #
    # Test integrity: pre-existing tests weakened by the turn (integrity_guard.py)
    # ------------------------------------------------------------------ #

    async def _final_test_integrity(self, report: VerificationReport) -> None:
        """
        A test_weakened finding: blocking until it was given back once (spend_integrity_block), informational when
        the request asks to change the tests. Only the files changed in the turn, ast / regex only.
        """
        if not self.test_integrity:
            return
        try:
            problems = await asyncio.to_thread(lambda: turn_problems(
                self.root, self._relative_originals(), self.started_at, self.request_text))
        except Exception as exc:                                  # a help: never breaks the verification
            logger.warning("Test-integrity check failed: %s", exc)
            return
        if problems:
            informational = asks_to_change_tests(self.request_text)
            report.findings.append(F.test_weakened(problems, details_text(problems, informational),
                                                   blocking=not self._integrity_spent, informational=informational))

    def spend_integrity_block(self, report: VerificationReport) -> None:
        """The test_weakened finding was given back to the model: from now on it is shown, never blocking again."""
        for finding in report.of_kind(F.TEST_WEAKENED):
            if finding.blocking:
                finding.block = False
                self._integrity_spent = True

    # ------------------------------------------------------------------ #
    # Red/green proof
    # ------------------------------------------------------------------ #

    async def _original_copy(self, changes: TurnChanges) -> tuple[Path | None, str]:
        """(copy with the original sources and the current tests, reason when not available)."""
        revert = dict(changes.sources)
        revert.update({k: v for k, v in changes.others.items() if not set(Path(k).parts[:-1]) & TEST_DIR_NAMES})
        if not revert:
            return None, "no source change in the turn"
        destination = self.work_dir / "original"
        copying = time.monotonic()
        try:
            await asyncio.to_thread(build_original_copy, self.root, destination, revert)
        except (WorktreeError, OSError) as exc:
            shutil.rmtree(destination, ignore_errors=True)
            return None, f"isolated copy not created: {exc}"
        finally:
            self.budget.charge("final", time.monotonic() - copying)
        framework = self._framework
        if framework and framework.name in ("pytest", "unittest"):
            module = next((m for m in (python_probe_module(r) for r in revert) if m), None)
            if module:
                try:
                    code, output = await self.executor(
                        [framework.python, "-c", f"import {module} as m; print(m.__file__)"], destination, 30,
                        python_env(destination))
                except asyncio.CancelledError:
                    shutil.rmtree(destination, ignore_errors=True)
                    raise
                except Exception as exc:              # unknown: the copy might import the real code (a false proof)
                    logger.warning("Editable-install check of the isolated copy failed: %s", exc)
                    shutil.rmtree(destination, ignore_errors=True)
                    return None, f"isolated copy not checked: {exc}"
                location = output.strip().splitlines()[-1] if output.strip() else ""
                if code == 0 and location and not Path(location).resolve().is_relative_to(destination.resolve()):
                    shutil.rmtree(destination, ignore_errors=True)
                    return None, ("the project is installed in its environment (editable install): an isolated copy "
                                  "would import the real code")
        return destination, ""

    async def _red_green(self, report: VerificationReport, framework: Framework, changes: TurnChanges,
                         copy_provider) -> None:
        if not changes.tests:
            return
        if not changes.sources:
            report.skipped.append("red/green proof skipped: only test files changed (no source change to prove against)")
            return
        targets: list[str] = []
        unsupported = []
        for relative, original in changes.tests.items():
            path = self.root / relative
            if not path.is_file():
                continue
            folder = Path(relative).parent.as_posix()
            found = changed_test_targets(framework.name, relative, original, path.read_text(encoding="utf-8", errors="replace"),
                                         "." if folder == "." else f"./{folder}")
            if found is None:
                unsupported.append(relative)
            else:
                targets += found
        if not targets:
            report.skipped.append(f"red/green proof skipped: not supported for {framework.name} test files"
                                  if unsupported else "red/green proof skipped: only test refactors (no new or changed "
                                                      "test functions)")
            return
        status = self.evidence.latest_status()
        missing = [t for t in targets if not any(target_matches(t, i, framework.name) for i in status)]
        if missing:
            ran = await self._run("final", "redgreen", test_ids=missing)
            if ran is not None:
                report.records.append(ran[0])
                status = self.evidence.latest_status()
        green = [t for t in targets
                 if (matched := [s for i, s in status.items() if target_matches(t, i, framework.name)])
                 and all(s in (PASSED, "skipped") for s in matched) and PASSED in matched]
        if not green:
            report.skipped.append("red/green proof skipped: the new tests do not pass in the project yet")
            return
        if self.budget.allowance("final") < MIN_RUN_S * 2:
            report.findings.append(F.not_run("no time left in the verification budget", "red/green proof"))
            return
        await self._status(msg("Verification: checking that the new tests fail without the code change"))
        copy, reason = await copy_provider()
        if copy is None:
            report.skipped.append(f"red/green proof skipped: {reason or 'no isolated copy'}")
            return
        ran = await self._run("final", "redgreen", test_ids=green, cwd=copy)
        if ran is None:
            report.findings.append(F.not_run("no time left in the verification budget", "red/green proof"))
            return
        record, outcome, _ = ran
        report.records.append(record)
        all_ids = [*record.passed, *record.failed, *record.errored, *record.skipped]
        ineffective, effective, unproven = [], [], []
        for target in green:
            matched = [i for i in all_ids if target_matches(target, i, framework.name)]
            if matched and all(i in record.passed for i in matched):
                ineffective.append(target)
            elif not record.timed_out and (reds := [i for i in matched if i in record.failed
                                                    and not wrong_red(outcome.failures.get(i, ""))]) \
                    and len(effective_ids(target, reds, status, framework.name)) == len(reds):
                effective.append(target)                 # it FAILS for the bug without the change, the same id passes
            else:
                # errored / not run / timed out in the original copy, or failed on an import, syntax, fixture or
                # missing-name error (wrong_red): red for an unrelated reason, not a proof either way
                unproven.append(target)
        report.proofs.append({"effective": effective, "ineffective": ineffective, "unproven": unproven, "checked": green})
        if unproven:
            report.skipped.append(f"red/green proof not conclusive for {len(unproven)} test(s): they errored, did "
                                  "not run or failed to load the old code in the original copy (not a failing "
                                  "assertion)")
        # A negative case (asserts only what must NOT happen, or a negative example of the request) passes on the old
        # code by nature: reported, not blocking (redgreen.negative_case)
        negative = [t for t in ineffective if negative_case(framework.name, self.root, t, self.negative_examples)]
        for group, is_negative in ((negative, True), ([t for t in ineffective if t not in negative], False)):
            if group:
                files = sorted({t.split("::", 1)[0] for t in group if "::" in t})
                report.findings.append(F.ineffective_test(group, files, negative=is_negative,
                                                          proven=bool(effective)))

    # ------------------------------------------------------------------ #
    # Coverage
    # ------------------------------------------------------------------ #

    def _coverage_findings(self, report: VerificationReport, tool: str, coverage_file: Path) -> None:
        changes = self.turn_changes()
        changed: dict[str, list[int]] = {}
        for relative, original in changes.sources.items():
            path = self.root / relative
            if path.is_file():
                lines = changed_lines(original, path.read_text(encoding="utf-8", errors="replace"))
                if lines:
                    changed[relative] = lines
        if not changed or not coverage_file.exists():
            return
        go_module = self._framework.go_module if self._framework else ""
        uncovered = uncovered_changed_lines(tool, coverage_file, self.root, changed, go_module)
        if uncovered:
            report.findings.append(F.uncovered_lines(uncovered))
