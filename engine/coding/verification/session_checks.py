"""
Checks of the verification session beyond the tests: static checks (only NEW problems of the changed files), the
app check, the deterministic security / quality gate and mutation testing, with their cards (a mixin of
VerificationSession).
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from engine.coding.verification import findings as F
from engine.coding.verification.app_check import AppCheckResult, detect_app, is_frontend_file, run_app_check
from engine.coding.verification.evidence import RunRecord
from engine.coding.verification.frameworks import Framework
from engine.coding.verification.redgreen import TurnChanges
from engine.coding.verification.security_gate import SecretHit, scan_secrets
from engine.coding.verification.static_checks import StaticOutcome, outcome_findings
from engine.core.i18n import msg
from engine.coding.verification.session_report import MIN_RUN_S, STANDARD, THOROUGH, VerificationReport, _read, logger


def _not_verified(report: VerificationReport, what: str, exc: BaseException) -> None:
    """A check that crashed gave no verdict: a skipped reason of the report ("not verified"), never a clean pass."""
    logger.warning("%s failed: %s", what.capitalize(), exc)
    reason = f"{what} not verified: the check crashed ({type(exc).__name__}: {exc})"[:300]
    if reason not in report.skipped:
        report.skipped.append(reason)


class ChecksMixin:
    """Static, app, security and mutation checks."""

    # ------------------------------------------------------------------ #
    # Static checks (only NEW problems of the changed files) and app check
    # ------------------------------------------------------------------ #

    def _relative_originals(self) -> dict[str, str | None]:
        result: dict[str, str | None] = {}
        for path, original in self.originals().items():
            relative = self.relative(path)
            if relative is not None:
                result[relative] = original
        for relative in self.changed:
            result.setdefault(relative, None)                     # no snapshot: treated as a new file
        return result

    @property
    def static_due(self) -> bool:
        return self.enabled and bool(self._changed_since_static)

    async def run_static(self, phase: str = "impact", files: list[str] | None = None) -> StaticOutcome:
        """Static checks of the files changed since the last check (phase "impact") or of the whole turn ("final")."""
        if files is None:
            files = sorted(self._changed_since_static) if phase == "impact" else list(self.changed)
        self._changed_since_static.clear()
        originals = self._relative_originals()
        # A file edited and put back is not a change
        files = [f for f in files if not ((self.root / f).is_file() and originals.get(f) is not None
                                          and _read(self.root / f) == originals.get(f))]
        if not files:
            return StaticOutcome()
        await self._status(msg("Verification: static checks of the changed files"))
        outcome = await self.static.check(files, originals, allowance=lambda: self.budget.allowance(phase),
                                          charge=lambda seconds: self.budget.charge(phase, seconds),
                                          project_scope=phase == "final")
        if outcome.checked and phase == "final":                 # the lint evidence of the final code
            note = f"{len(outcome.new)} new problem(s), {outcome.pre_existing} pre-existing (not counted)"
            self.evidence.record(RunRecord(
                kind="lint", source="static", command=", ".join(outcome.checked), selection=list(outcome.files),
                exit_code=1 if outcome.new else 0, duration_s=round(outcome.duration_s, 3), changed_files=list(self.changed),
                edit_generation=self.generation, note=note))
        return outcome

    async def _final_static(self, report: VerificationReport) -> None:
        try:
            outcome = await self.run_static("final")
        except Exception as exc:                                  # a broken linter never breaks the verification
            _not_verified(report, "static checks", exc)
            return
        self.static_outcome = outcome if (outcome.checked or outcome.skipped) else None
        report.findings += outcome_findings(outcome)
        report.skipped += [reason for reason in outcome.skipped if reason not in report.skipped]

    def app_check_due(self) -> bool:
        """standard: a frontend file changed; thorough: any change of a web project; light: never."""
        if self.level == THOROUGH:
            return bool(self.changed)
        if self.level == STANDARD:
            return any(is_frontend_file(f) for f in self.changed)
        return False

    async def check_app(self, phase: str = "final", url: str = "") -> AppCheckResult:
        """Starts the project's web app, renders it in the headless browser, stops it (within the budget)."""
        shots = self.screenshot_dir or (self.work_dir / "app")
        shot = shots / f"app_check_{time.strftime('%Y%m%d_%H%M%S')}_{self._run_counter}.png"
        self._run_counter += 1

        async def status(address: str) -> None:
            await self._status(msg("Verification: opening the app in the headless browser ({url})", url=address))

        allowance = self.budget.allowance(phase)
        started = time.monotonic()
        try:
            result = await run_app_check(self.root, python=self.python, screenshot_path=shot, budget_s=allowance,
                                         launcher=self.launcher, url=url, log_dir=self.work_dir / "app-logs",
                                         status=status)
        finally:
            self.budget.charge(phase, time.monotonic() - started)
        self.note_app_check(result)
        return result

    def note_app_check(self, result: AppCheckResult) -> None:
        """An app check made here or by the check_app tool: shown in the card, reused at the end if still fresh."""
        if result.screenshot is not None and result.screenshot_file is None and self.register_file is not None:
            try:
                result.screenshot_file = self.register_file(result.screenshot)
            except Exception as exc:
                logger.info("Screenshot of the app not registered: %s", exc)
        if result.applicable:
            self.app_result = result
            self._app_generation = self.generation

    async def _final_app_check(self, report: VerificationReport) -> None:
        if not self.app_check_due():
            return
        result = self.app_result if self._app_generation == self.generation and self.app_result is not None else None
        try:
            if result is None:
                if await asyncio.to_thread(detect_app, self.root, self.python) is None:
                    return
                result = await self.check_app("final")
        except Exception as exc:
            _not_verified(report, "app check", exc)
            return
        report.findings += result.findings()

    async def _final_visual_check(self, report: VerificationReport, tests_ran: bool = True) -> None:
        """DESK-16: once the tests pass, the desktop agent reads the app's window (visual_handoff.py, only with
        desktop_agent.visual_handoff on and a declared window); each defect blocks like a failing test. No test
        framework: the check runs, and the item stays open for want of tests."""
        handoff = getattr(self, "visual_handoff", None)
        if handoff is None:
            return
        try:
            failing = report.blocking or report.of_kind(F.REGRESSION) or any(report.of_kind(kind)
                                                                              for kind in F.NEW_TEST_KINDS)
            await handoff.run((not failing) if tests_ran else None, task=self.request_text)
        except Exception as exc:                                  # no verdict: the item stays open, never a pass
            _not_verified(report, "visual check", exc)
            return
        report.findings += handoff.findings()

    def static_card(self) -> dict | None:
        return self.static_outcome.to_dict() if self.static_outcome is not None else None

    # ------------------------------------------------------------------ #
    # Deterministic security / quality gate and mutation testing
    # ------------------------------------------------------------------ #

    def _changed_with_originals(self) -> dict[str, str | None]:
        """Files changed in the turn (edited and put back excluded) -> original content (None = new file)."""
        originals = self._relative_originals()
        return {f: originals.get(f) for f in self.changed
                if not ((self.root / f).is_file() and originals.get(f) is not None
                        and _read(self.root / f) == originals.get(f))}

    async def _final_security(self, report: VerificationReport) -> None:
        """Secrets (every level), SAST and dependency audit (standard+), licenses: only what the turn introduced."""
        changes = self._changed_with_originals()
        if not changes:
            return
        await self._status(msg("Verification: security checks of the changed files"))
        try:
            outcome = await self.security.check(changes, allowance=lambda: self.budget.allowance("final"),
                                                charge=lambda seconds: self.budget.charge("final", seconds))
        except Exception as exc:                                  # a broken tool never breaks the verification
            _not_verified(report, "security checks", exc)
            return
        self.security_outcome = outcome
        report.findings += outcome.findings()
        for item in outcome.not_run:
            reason = f"{item['what']} not run: {item['why']}"
            if reason not in report.skipped:
                report.skipped.append(reason)

    def secrets_after_edit(self, path: Path) -> list[SecretHit]:
        """NEW secrets written by an edit of `path` that were not reported yet (immediate note to the model)."""
        from engine.coding.verification.security_gate import is_env_file, is_gitignored

        relative = self.relative(path)
        if relative is None or not Path(path).is_file():
            return []
        current = _read(Path(path))
        if not current:
            return []
        original = self._snapshots.get(Path(path).resolve())
        before = {hit.fingerprint for hit in scan_secrets(original, relative)} if original else set()
        hits = [hit for hit in scan_secrets(current, relative)
                if hit.fingerprint not in before and hit.fingerprint not in self._secrets_noted]
        # called on the event loop after an edit: the .gitignore files only (git itself runs at the end of the turn)
        if hits and is_env_file(relative) and is_gitignored(self.root, relative, use_git=False):
            return []                                             # the right place for secrets
        self._secrets_noted.update(hit.fingerprint for hit in hits)
        return hits

    async def run_mutation(self, files: list[str] | None = None, *, max_mutants: int | None = None,
                           budget_s: float | None = None, only_lines: dict[str, set[int]] | None = None,
                           phase: str = "final"):
        """Mutation testing of the turn's changed lines (or of `files` / `only_lines`); MutationReport."""
        from engine.coding.verification.mutation import MutationReport, MutationTester

        framework = await self.framework()
        if framework is None:
            return MutationReport(not_run=self._no_framework)
        turn = self.turn_changes()
        known = {**turn.sources, **turn.others}
        # a file not changed in the turn has no original: every line of it is mutated
        sources = {f: known.get(f) for f in files} if files else dict(turn.sources)
        if phase == "final":
            budget = min(budget_s or self.mutation_max_s, self.budget.allowance("final"))
        else:
            budget = budget_s or self.mutation_max_s              # the mutation_test tool: its own budget
        tester = MutationTester(self.root, framework, executor=self.executor, work_dir=self.work_dir, status=self.status)
        started = time.monotonic()
        try:
            return await tester.run(sources, max_mutants=max_mutants or self.mutation_max_mutants, budget_s=budget,
                                    only_lines=only_lines)
        finally:
            if phase == "final":
                self.budget.charge(phase, time.monotonic() - started)

    async def _final_mutation(self, report: VerificationReport, framework: Framework, changes: TurnChanges,
                              max_mutants: int | None = None, budget_s: float | None = None) -> None:
        """
        Surviving mutants of the changed lines, never blocking, given to the model once: thorough (all the mutants
        of the settings), or standard with a small sample when the turn added tests (max_mutants, budget_s).
        """
        if not changes.sources:
            return
        if report.of_kind(F.REGRESSION) or any(f.blocking for f in report.findings):
            report.skipped.append("mutation testing skipped: fix the failing checks first")
            return
        if self.budget.allowance("final") < MIN_RUN_S * 4:
            report.findings.append(F.not_run("no time left in the verification budget", "mutation testing"))
            return
        gated = self.heavy_gate("mutation", budget_s or self.mutation_max_s) if self.heavy_gate is not None else ""
        if gated:
            report.skipped.append(f"mutation testing skipped: {gated}")
            return
        await self._status(msg("Verification: mutation testing of the changed lines"))
        try:
            result = await self.run_mutation(phase="final", max_mutants=max_mutants, budget_s=budget_s)
        except Exception as exc:
            _not_verified(report, "mutation testing", exc)
            return
        self.mutation_report = result
        self._mutation_generation = self.generation
        if result.not_run or result.no_verdict():
            report.skipped.append(f"mutation testing not run: {result.not_run or result.no_verdict()}")
            return
        finding = result.finding()
        if finding is not None:
            report.findings.append(finding)

    def mutation_note(self) -> str:
        """The surviving mutants for the model, ONCE per turn (thorough; standard when the turn added tests)."""
        if self._mutation_note_sent or self.mutation_report is None or self._mutation_generation != self.generation:
            return ""
        note = self.mutation_report.note_for_model()
        if note:
            self._mutation_note_sent = True
        return note

    def security_card(self) -> dict | None:
        return self.security_outcome.to_dict() if self.security_outcome is not None else None

    def mutation_card(self) -> dict | None:
        return self.mutation_report.to_dict() if self.mutation_report is not None else None

    def app_card(self) -> dict | None:
        return self.app_result.to_card() if self.app_result is not None else None
