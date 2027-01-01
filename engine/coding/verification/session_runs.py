"""
Test runs of the verification session: running a phase within the budget, the baseline before the first edit,
the impact runs after a batch of edits and the analysis of a run (classification, flaky re-runs, the check in the
original copy) (a mixin of VerificationSession).
"""

from __future__ import annotations

import asyncio
import re
import shlex
import time
from pathlib import Path
from typing import Any

from engine.coding.verification import classification as C
from engine.coding.verification import findings as F
from engine.coding.verification.evidence import ERROR, FAILED, PASSED, RunRecord
from engine.coding.verification.frameworks import RunOutcome, parse_outcome, plan_run
from engine.coding.verification.build_adapters import filter_slow_tests
from engine.coding.verification.history import content_hash
from engine.coding.verification.opaque_failures import new_lines
from engine.coding.verification.impact import Selection, count_test_files, select_tests
from engine.coding.verification.redgreen import TurnChanges, changed_test_targets
from engine.core.i18n import msg
from engine.coding.verification.session_report import (
    LIGHT, MAX_FLAKY_RERUNS, MIN_RUN_S, SMALL_SUITE_FILES, STANDARD, THOROUGH, VerificationReport
)

# A failure that a re-run cannot change (agent.flaky_rerun_skip_deterministic): an import, syntax or collection error
# fails the same way alone (bench 2026-12-12: the same ImportError re-run in two tasks, time lost for nothing)
DETERMINISTIC_FAILURE = re.compile(
    r"\b(?:ImportError|ModuleNotFoundError|SyntaxError|IndentationError|TabError)\b|ERROR collecting|"
    r"error while importing|Cannot find module|does not provide an export named")


def deterministic_failure(text: str) -> bool:
    """True when the failure text shows an error a re-run of the same code cannot change."""
    return bool(text) and DETERMINISTIC_FAILURE.search(text) is not None


class RunsMixin:
    """Running the tests: baseline, impact runs and their analysis."""

    # ------------------------------------------------------------------ #
    # Running
    # ------------------------------------------------------------------ #

    async def _run(self, phase: str, source: str, *, files: list[str] | None = None, packages: list[str] | None = None,
                   test_ids: list[str] | None = None, full: bool = False, cwd: Path | None = None,
                   coverage: str = "") -> tuple[RunRecord, RunOutcome, Path | None] | None:
        framework = await self.framework()
        if framework is None:
            return None
        cwd = cwd or self.root
        self._run_counter += 1
        artifacts = self.work_dir / "artifacts" / str(self._run_counter)
        # in a thread: planning may run a tool (ctest --version) and touches the artifacts folder
        planned = await asyncio.to_thread(plan_run, framework, cwd, artifacts, files=None if full else files,
                                          packages=None if full else packages, test_ids=None if full else test_ids,
                                          coverage=coverage)
        if planned is None:
            return None
        timeout = self.budget.allowance(phase)
        if timeout < MIN_RUN_S:
            return None
        by_turn, cut_note = self.budget.clamped, self.budget.cut_note(timeout)     # the caller's time budget decided
        environment = dict(planned.env)
        if cwd != self.root and framework.name == "cargo":
            environment["CARGO_TARGET_DIR"] = str(self.root / "target")       # reuse the built dependencies
        started = time.monotonic()
        try:
            code, output = await self.executor(planned.command, cwd, timeout, environment)
            for post in planned.post_commands:
                await self.executor(post, cwd, max(MIN_RUN_S, min(60.0, self.budget.allowance(phase))), environment)
        finally:
            elapsed = time.monotonic() - started
            self.budget.charge(phase, elapsed)
        timed_out = code == -1 and "Timed out" in output
        outcome = parse_outcome(framework, code, output, planned.report_file, cwd)
        # every selected item (test files AND packages: a build adapter may select both), so a later phase that needs
        # the same items recognises this run as covering them (_fresh_record)
        selection = [] if full else list(test_ids) if test_ids else [*(files or []), *(packages or [])]
        record = RunRecord(
            kind="test", source=source, command=shlex.join(planned.command), framework=framework.name, selection=selection,
            full_suite=full or not selection, passed=outcome.ids(PASSED), failed=outcome.ids(FAILED),
            errored=outcome.ids(ERROR), skipped=outcome.ids("skipped"), duration_s=round(elapsed, 3), exit_code=code,
            timed_out=timed_out, changed_files=list(self.changed), edit_generation=self.generation,
            in_copy=cwd != self.root)
        if timed_out:
            record.note = cut_note
        self.evidence.record(record)
        if self.command_watch.table is not None:
            await asyncio.to_thread(self.command_watch.absorb)       # what the tests write is not an edit
        if not record.in_copy:
            self._failure_texts.update(outcome.failures)
            self._failing_lines.update(outcome.failing_lines)
            self._track_failures(record)
            items = selection if not test_ids else []
            if not (timed_out and by_turn):          # a run the turn's end stopped says nothing about its duration
                self.history.record_run(framework.name, items, outcome.durations, elapsed,
                                        record.full_suite and not test_ids, timed_out, some_tests=bool(test_ids))
            await self.history.save_async()
        return record, outcome, planned.coverage_file

    # ------------------------------------------------------------------ #
    # Baseline
    # ------------------------------------------------------------------ #

    async def run_baseline(self, about_to_change: list[str], early: bool = False) -> VerificationReport | None:
        """
        The tests before the first change (the cached ones when the project is unchanged). early: started before the
        model asked for an edit (early_baseline.py): only the whole suite, else None and the baseline stays pending.
        """
        report = VerificationReport("baseline")
        started = time.monotonic()
        framework = await self.framework()
        if framework is None:
            self.baseline_state = "skipped"
            self._skip(report, self._no_framework)
            return self._finish(report, started)
        hashing = time.monotonic()
        digest = await asyncio.to_thread(content_hash, self.root)
        self.budget.charge("baseline", time.monotonic() - hashing)
        cached = self.history.baseline(digest, framework.name)
        if cached:
            self._adopt_baseline(cached)
            report.records.append(self.evidence.record(RunRecord(
                kind="test", source="baseline", command="(cached baseline)", framework=framework.name,
                selection=list(cached.get("items", [])), full_suite=bool(cached.get("full")),
                passed=[i for i, s in cached["statuses"].items() if s == PASSED],
                failed=[i for i, s in cached["statuses"].items() if s == FAILED],
                errored=[i for i, s in cached["statuses"].items() if s == ERROR], cached=True,
                note="baseline reused: the project content is unchanged since it was measured")))
            return self._finish(report, started)
        test_files = await asyncio.to_thread(count_test_files, self.root, framework.name)
        allowance = self.budget.allowance("baseline")
        estimate = self.history.estimate_full(framework.name, test_files)
        # light: an unmeasured suite is never tried whole (the tests of the files about to change instead)
        use_full = (not framework.selectable or (estimate is not None and estimate <= allowance)
                    or (estimate is None and test_files <= SMALL_SUITE_FILES and self.level != LIGHT))
        selection = Selection(full=True)
        if not use_full and early:
            return None                              # the files about to change decide: at the first edit, as before
        if not use_full:
            selection = await asyncio.to_thread(select_tests, self.root, about_to_change, framework.name, framework.go_module,
                                                framework)
            if selection.full:
                self.baseline_state = "skipped"
                self._skip(report, f"baseline not run: the whole suite (~{estimate or 0:.0f} s) does not fit the "
                                   f"baseline budget ({allowance:.0f} s)")
                return self._finish(report, started)
            if selection.empty:
                self._adopt_baseline({"framework": framework.name, "statuses": {}, "items": [], "full": False, "failures": {}})
                return self._finish(report, started)
        await self._status(msg("Verification: running the existing tests before the first change (baseline)"))
        ran = await self._run("baseline", "baseline", files=selection.files, packages=selection.packages, full=selection.full)
        if ran is None:
            self.baseline_state = "skipped"
            self._skip(report, "baseline not run: no time left in the verification budget")
            return self._finish(report, started)
        record, outcome, _ = ran
        report.records.append(record)
        if record.timed_out:
            self.baseline_state = "skipped"
            self._skip(report, f"baseline incomplete: the tests did not finish in {self.budget.allowance('baseline') + record.duration_s:.0f} s")
            return self._finish(report, started)
        entry = self.history.store_baseline(digest, framework.name, outcome.statuses, selection.items(),
                                            selection.full, outcome.failures, outcome.failing_lines)
        await self.history.save_async()
        self._adopt_baseline(entry)
        return self._finish(report, started)

    def _adopt_baseline(self, entry: dict[str, Any]) -> None:
        self.baseline = entry
        self.baseline_state = "done"
        self.evidence.baseline_failures = {i for i, s in entry.get("statuses", {}).items() if s in (FAILED, ERROR)}

    def _item_of(self, test_id: str) -> str:
        """The selectable item (test file / package / crate) a test id belongs to."""
        framework = self._framework.name if self._framework else ""
        if framework == "unittest":
            parts = test_id.split(".")
            for cut in range(len(parts), 0, -1):
                candidate = "/".join(parts[:cut]) + ".py"
                if (self.root / candidate).is_file():
                    return candidate
            return test_id
        return test_id.split("::", 1)[0]

    def _classify(self, test_id: str, new_tests: set[str]) -> str:
        verdict = C.classify(test_id, self.baseline, new_tests, self._framework.name if self._framework else "", self._item_of)
        return C.UNKNOWN if verdict == C.PRE_EXISTING and self._new_failing_lines(test_id) else verdict

    def _new_failing_lines(self, test_id: str) -> list[str]:
        """What a run without test names reports now and did not in the baseline: it failed before too, but not so."""
        before = ((self.baseline or {}).get("failing_lines") or {}).get(test_id)
        return new_lines(before, self._failing_lines.get(test_id))

    def _new_test_ids(self, changes: TurnChanges | None = None) -> set[str]:
        framework = self._framework
        if framework is None:
            return set()
        changes = changes if changes is not None else self.turn_changes()
        found: set[str] = set()
        for relative, original in changes.tests.items():
            path = self.root / relative
            if not path.is_file():
                continue
            current = path.read_text(encoding="utf-8", errors="replace")
            package = "./" + Path(relative).parent.as_posix() if Path(relative).parent.as_posix() != "." else "."
            targets = changed_test_targets(framework.name, relative, original, current, package)
            found.update(targets or [])
        return found

    # ------------------------------------------------------------------ #
    # Impact (after a batch of edits)
    # ------------------------------------------------------------------ #

    async def run_impact(self) -> VerificationReport | None:
        """Tests related to the files changed since the last test run (debounced by the caller)."""
        if not self.impact_due:
            return None
        report = VerificationReport("impact")
        started = time.monotonic()
        changed = sorted(self._changed_since_impact)
        self._changed_since_impact.clear()
        self._impact_generation = self.generation
        framework = await self.framework()
        if framework is None:
            self._skip(report, self._no_framework)
            return self._finish(report, started)
        selection = await self._selection_for(changed)
        if selection.empty:
            self._skip(report, f"no tests related to {', '.join(changed[:4])}")
            return self._finish(report, started)
        estimate = (self.history.estimate_full(framework.name, await asyncio.to_thread(count_test_files, self.root, framework.name))
                    if selection.full else self.history.estimate(framework.name, selection.items()))
        allowance = self.budget.allowance("impact")
        if estimate is not None and estimate > allowance:
            self._skip(report, f"related tests not run after the edits: estimated {estimate:.0f} s, budget left for "
                               f"intermediate runs {allowance:.0f} s (they run at the end)")
            self._changed_since_impact.update(changed)
            return self._finish(report, started)
        await self._status(msg("Verification: running the tests related to the changes ({count} items)",
                               count=len(selection.items()) or 1))
        self.evidence.test_selection = {item: reason for item, reason in selection.reasons.items()}   # "why these tests"
        ran = await self._run("impact", "impact", files=selection.files, packages=selection.packages, full=selection.full)
        if ran is None:
            self._skip(report, "related tests not run: no time left in the intermediate budget")
            return self._finish(report, started)
        record = ran[0]
        report.records.append(record)
        await self._analyse(record, report, "impact", allow_copy=False)
        return self._finish(report, started)

    async def _selection_for(self, changed: list[str]) -> Selection:
        framework = self._framework
        selection = await asyncio.to_thread(select_tests, self.root, changed, framework.name, framework.go_module,
                                            framework)
        if selection.files and not framework.include_slow:
            # integration / e2e tests: only at "thorough" or when the change touches them (build_adapters.py)
            kept, deferred = await asyncio.to_thread(filter_slow_tests, self.root, selection.files, changed, False)
            if deferred:
                selection = Selection(kept, selection.packages, selection.full,
                                      {k: v for k, v in selection.reasons.items() if k not in deferred})
                if selection.empty:
                    selection.reasons["*"] = "only integration / e2e tests are related (they run at thorough)"
        if self.preview_tests and framework.name in ("pytest", "unittest", "node", "jest", "vitest"):
            # EV-6: the tests of the consumers listed before the first edit (impact_preview.py)
            kept = {t: why for t, why in self.preview_tests.items() if (self.root / t).is_file()}
            selection = selection.merge(Selection(files=sorted(kept), reasons=kept))
        # tests that failed earlier in the turn are run again: their fix must be seen too
        previously_failing = {self._item_of(i) for i in self._turn_failures if not i.startswith("[")}
        if framework.name in ("pytest", "unittest", "node", "jest", "vitest"):
            extra = [i for i in previously_failing if (self.root / i).is_file()]
            selection = selection.merge(Selection(files=extra))
        elif framework.name in ("go", "cargo"):
            extra = [i for i in previously_failing if i and not i.startswith("?")]
            selection = selection.merge(Selection(packages=extra))
        elif framework.selectable:                         # build_adapters.py: file-style ids or workspace packages
            selection = selection.merge(Selection(files=[i for i in previously_failing if (self.root / i).is_file()],
                                                  packages=[i for i in previously_failing if i in framework.packages]))
        return selection

    # ------------------------------------------------------------------ #
    # Analysis of a run: classification, flaky re-runs, original-copy check
    # ------------------------------------------------------------------ #

    async def _analyse(self, record: RunRecord, report: VerificationReport, phase: str, allow_copy: bool,
                       already: set[str] | None = None, copy_provider=None) -> None:
        failing = [i for i in record.failing() if not already or i not in already]
        if record.timed_out:
            # killed by the budget: its partial results prove nothing (a timeout is not a regression)
            report.findings.append(F.not_run(f"the tests did not finish in time ({record.note})", "tests"))
            return
        if not failing:
            return
        changes = self.turn_changes()
        classes = {i: self._classify(i, self._new_test_ids(changes)) for i in failing}
        pending = not changes.sources                   # no source edit yet: the turn's own tests fail as expected
        changed = {i: lines for i in failing if (lines := self._new_failing_lines(i))}
        for test_id in failing:                         # the evidence must not call a new failure "already failing"
            if test_id in changed:
                self.evidence.baseline_failures.discard(test_id)
            elif test_id in self._failing_lines and classes[test_id] == C.PRE_EXISTING:
                self.evidence.baseline_failures.add(test_id)
        candidates = [i for i in failing if classes[i] != C.PRE_EXISTING and not (pending and classes[i] == C.NEW_TEST)]
        flaky: list[str] = []
        together: list[str] = []                        # pass alone, fail with the others
        framework = self._framework
        if self.level in (STANDARD, THOROUGH) and framework and framework.selectable:
            rerunnable = [i for i in candidates if i not in changed and not i.startswith(("[", "?"))
                          and not (getattr(self, "skip_deterministic_reruns", True)
                                   and deterministic_failure(self._failure_texts.get(i, "")))][:MAX_FLAKY_RERUNS]
            if rerunnable:
                await self._status(msg("Verification: re-running {count} failing test(s) alone to check if they are flaky",
                                       count=len(rerunnable)))
            for test_id in rerunnable:
                ran = await self._run(phase, "flaky_rerun", test_ids=[test_id])
                if ran is None:
                    break
                rerun, _, _ = ran
                report.records.append(rerun)
                if rerun.passed and not rerun.failing():
                    flaky.append(test_id)
            if flaky:
                flaky, together = await self._flaky(flaky, record, report, phase)
        unknown = [i for i in candidates if classes[i] == C.UNKNOWN and i not in flaky and i not in changed]
        if unknown and allow_copy and copy_provider is not None:
            resolved = await self._check_in_original(unknown, phase, report, copy_provider)
            for test_id, verdict in resolved.items():
                classes[test_id] = verdict
        regressions = [i for i in failing if classes[i] in (C.REGRESSION, C.UNKNOWN) and i not in flaky]
        confirmed = all(classes[i] == C.REGRESSION for i in regressions)
        own_tests = [i for i in failing if classes[i] == C.NEW_TEST and i not in flaky]
        pre = [i for i in failing if classes[i] == C.PRE_EXISTING]
        if regressions:
            details = self._classified_details(regressions)
            details = C.together_note([i for i in together if i in regressions]) + details
            if changed:
                shown = "\n".join(line for lines in changed.values() for line in lines[:12])
                details = ("This command was failing before the changes too, but these lines are new: check that the "
                           f"changes did not cause them.\n{shown}\n" + details)
            elif not confirmed:
                details = ("Some of these tests were not covered by the baseline: they may have been failing before "
                           "the changes too.\n" + details)
            report.findings.append(F.regression(regressions, details, confirmed=confirmed))
        if own_tests:                                   # the tests written in this turn (classification.py)
            details = C.together_note([i for i in together if i in own_tests]) + self._classified_details(own_tests)
            report.findings.append(C.new_test_finding(own_tests, details, phase,
                                                      bool(changes.sources), getattr(self, "tests_pin_current", False)))
        if pre:
            report.findings.append(F.pre_existing(pre))
        if flaky:
            report.findings.append(F.flaky(flaky))

    async def _flaky(self, alone: list[str], record: RunRecord, report: VerificationReport,
                     phase: str) -> tuple[list[str], list[str]]:
        """
        (flaky tests, tests that fail with the others) among the failing ones that pass when run alone. Passing alone
        does not make a test flaky: state leaked by the change (a mutable default argument, a cache) breaks a test only
        after another one. So the same run is repeated once, and only a test that now passes there too is flaky; when it
        cannot be repeated a test is flaky only without a passing baseline to contradict it.
        """
        framework = self._framework
        named = any("::" in item for item in record.selection)
        packages = [i for i in record.selection if framework.name in ("go", "cargo") or i in framework.packages]
        files = [i for i in record.selection if i not in packages]
        ran = await self._run(phase, "group_rerun", full=record.full_suite, test_ids=record.selection if named else None,
                              files=None if named else files, packages=None if named else packages)
        if ran is None or ran[0].timed_out:
            passed_before = {i for i in alone if self._classify(i, set()) == C.REGRESSION}
            return [i for i in alone if i not in passed_before], [i for i in alone if i in passed_before]
        report.records.append(ran[0])
        passing = set(ran[0].passed)
        return [i for i in alone if i in passing], [i for i in alone if i not in passing]

    def _classified_details(self, test_ids: list[str]) -> str:
        return C.classified_details(self.root, self.changed, self._failure_texts, test_ids, self.request_text)

    async def _check_in_original(self, test_ids: list[str], phase: str, report: VerificationReport,
                                 copy_provider) -> dict[str, str]:
        """Unchanged failing tests outside the baseline: run them on the original sources."""
        selectable = [i for i in test_ids if not i.startswith(("[", "?"))]
        if not selectable:
            return {}                                    # an empty selection would run the whole suite in the copy
        copy, _ = await copy_provider()
        if copy is None:
            return {}
        ran = await self._run(phase, "original_check", test_ids=selectable, cwd=copy)
        if ran is None:
            return {}
        record, _, _ = ran
        report.records.append(record)
        verdict = {}
        for test_id in test_ids:
            # only a FAILURE in the original proves it was broken before: an error there may come from the copy itself
            # (a file it lacks, a fixture setup), and would hide a regression (review 2026-10-29)
            if test_id in record.failed:
                verdict[test_id] = "pre_existing"
                self.evidence.baseline_failures.add(test_id)
            elif test_id in record.passed:
                verdict[test_id] = "regression"
        return verdict
