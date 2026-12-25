"""
Verification session of one coding turn (see the package docstring for the API and the phases).
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from engine.coding.verification.app_check import AppCheckResult, Launcher
from engine.coding.verification.command_changes import CommandWatch
from engine.coding.verification.evidence import EvidenceLog, RunRecord
from engine.coding.verification.frameworks import Framework, detect_framework, no_framework_reason
from engine.coding.verification.history import ProjectHistory
from engine.coding.verification.redgreen import TurnChanges
from engine.coding.verification.security_gate import SecurityGate, SecurityOutcome
from engine.coding.verification.static_checks import StaticChecker, StaticOutcome
from engine.coding.verification.session_checks import ChecksMixin
from engine.coding.verification.session_final import FinalMixin
from engine.coding.verification.session_report import (  # noqa: F401 - re-exported: importable from here
    BASELINE_SHARE, Budget, DEFAULT_MAX_S, Executor, IMPACT_SHARE, LEVELS, LIGHT, MAX_FIX_ROUNDS, MAX_FLAKY_RERUNS,
    MIN_RUN_S, NEW_TESTS_MUTANTS, NEW_TESTS_MUTATION_S, OFF, SMALL_SUITE_FILES, STANDARD, StatusCallback,
    TEST_DIR_NAMES, THOROUGH, VerificationReport, _read, default_executor
)
from engine.coding.verification.session_runs import RunsMixin

logger = logging.getLogger(__name__)


class VerificationSession(RunsMixin, FinalMixin, ChecksMixin):
    """
    The verification of one coding turn: this class keeps the state and the hooks the agent loop calls; test runs
    (session_runs.py), the final verification (session_final.py) and the static / app / security / mutation checks
    (session_checks.py) are its mixins.
    """

    def __init__(self, root: Path, *, level: str = STANDARD, max_seconds: float = 0, python: str = "",
                 configured_command: str = "", store_dir: Path | None = None, work_dir: Path | None = None,
                 executor: Executor | None = None, checkpoints=None, conversation_id: str = "",
                 status: StatusCallback | None = None, launcher: Launcher | None = None,
                 screenshot_dir: Path | None = None, register_file: Callable[[Path], dict] | None = None,
                 security: dict | None = None, local_tools: Callable[[], bool] | None = None,
                 light_baseline: bool = False, test_integrity: bool = True, keep_history: bool = True):
        self.root = Path(root).resolve()
        # agent.verification_light_baseline: the baseline also at "light" (the cached one, else only the tests of the
        # files about to change unless the whole suite is known to fit), so a light / lean turn tells a regression
        # from a test that was already failing
        self.light_baseline = bool(light_baseline)
        self.level = level if level in LEVELS else STANDARD
        self.budget = Budget(max_seconds if max_seconds and max_seconds > 0 else DEFAULT_MAX_S[self.level])
        self.python = python or sys.executable
        self.configured_command = configured_command
        # shared by the chats of the project; keep_history=False (a temporary chat): read, never saved nor shared
        self.history = ProjectHistory.for_project(store_dir, self.root, keep=keep_history)
        self._own_work_dir = work_dir is None
        self.work_dir = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="carlegid-verify-"))
        self.executor: Executor = executor or default_executor
        self.checkpoints = checkpoints
        self.conversation_id = conversation_id
        self.status = status
        self.evidence = EvidenceLog()
        self.generation = 0
        self.changed: list[str] = []                  # relative paths changed in the turn, in order
        self._snapshots: dict[Path, str | None] = {}  # originals read before the first edit of each file
        self._changed_since_impact: set[str] = set()
        self.command_watch = CommandWatch(self.root)              # files changed by commands (command_changes.py)
        self._command_originals: dict[Path, str | None] = {}      # ... and how they were before the first command
        # EV-6 (agent.impact_preview): the impact list made before the first edit and the tests of its consumers,
        # merged into every impact / final selection (impact_preview.py, session_runs._selection_for)
        self.impact_preview = None
        self.preview_tests: dict[str, str] = {}
        self._impact_generation = 0
        self.final_generation = -1
        self.fix_rounds = 0
        self.baseline: dict[str, Any] | None = None
        self.baseline_state = "pending"               # pending | done | skipped
        self._framework: Framework | None = None
        self._framework_checked = False
        self._no_framework = "no test framework recognised in the project"     # with the missing tools, when known
        self._failure_texts: dict[str, str] = {}
        self._failing_lines: dict[str, list[str] | None] = {}     # of the runs without test names (opaque_failures.py)
        self._turn_failures: set[str] = set()         # failing in a run of this turn and not seen passing since
        self._run_counter = 0
        self.reports: list[VerificationReport] = []
        self.last_report: VerificationReport | None = None
        # Static checks and app check (static_checks.py, app_check.py)
        self.static = StaticChecker(self.root, level=self.level, python=self.python, executor=self.executor,
                                    work_dir=self.work_dir, local_tools=local_tools)
        self._changed_since_static: set[str] = set()
        self.static_outcome: StaticOutcome | None = None      # new problems of the turn at the last final check
        self.launcher = launcher                              # None: started without sandbox (tests, other runners)
        self.screenshot_dir = screenshot_dir
        self.register_file = register_file
        self.app_result: AppCheckResult | None = None
        self._app_generation = -1
        self.visual_handoff = None        # DESK-16 (visual_handoff.py): the desktop agent's check of the app's window
        # Deterministic security / quality gate (security_gate.py) and mutation testing (mutation.py)
        options = dict(security or {})
        self.security = SecurityGate(self.root, level=self.level, python=self.python, executor=self.executor,
                                     work_dir=self.work_dir, license_allow=options.get("license_allow") or None,
                                     license_blocking=bool(options.get("license_blocking", False)))
        self.security_outcome: SecurityOutcome | None = None
        self.mutation_max_mutants = int(options.get("mutation_max_mutants") or 20)
        self.mutation_max_s = float(options.get("mutation_max_s") or 240)
        # agent.mutation_on_new_tests: at "standard", when the turn added or changed tests and they pass, a cheap
        # sample of mutants (NEW_TESTS_MUTANTS, NEW_TESTS_MUTATION_S) tells the model what its tests do not catch
        self.mutation_on_new_tests = bool(options.get("mutation_on_new_tests", True))
        # ... the sample's size (agent.mutation_standard_mutants / mutation_standard_max_s; defaults 6 / 60 s)
        self.mutation_standard_mutants = max(1, int(options.get("mutation_standard_mutants") or NEW_TESTS_MUTANTS))
        self.mutation_standard_max_s = max(MIN_RUN_S, float(options.get("mutation_standard_max_s")
                                                             or NEW_TESTS_MUTATION_S))
        # agent.mutation_small_models (loop_hooks.create_session, small_turn.mutation_sample): request text -> whether
        # that sample runs for the turn's model; None = always (as before)
        self.mutation_wanted: Callable[[str], bool] | None = None
        # agent.verification_parallel_final: the final static / security / integrity checks beside the related tests
        self.parallel_final = True
        self._early_baseline: asyncio.Task | None = None        # early_baseline.py: the baseline started at step 1
        self.negative_examples: list[str] = []                # inputs of the Intent Contract's negative examples
        self.tests_pin_current = False      # the new tests must pass on the current code (test_evidence.mark_pinned)
        self.mutation_report = None                           # MutationReport of the last final verification
        self._mutation_generation = -1
        self._mutation_note_sent = False
        self._secrets_noted: set[str] = set()                 # fingerprints already given to the model after an edit
        # Adaptive strategy budget (engine/agents/strategy/strategy_budget/ TurnBudget.heavy_gate): at "thorough", the
        # mutation testing and the forced full suite ask it; "" = run as configured, else the reason they are skipped
        self.heavy_gate: Callable[[str, float | None], str] | None = None
        # Test-integrity guard (integrity_guard.py, agent.test_integrity_guard): pre-existing tests weakened in the
        # turn block its end once; informational when the request (set by loop_hooks.turn_end_gate) asks for it
        self.test_integrity = bool(test_integrity)
        self.request_text = ""
        self.started_at = time.time()                         # wall clock: backups written by commands are newer
        self._integrity_spent = False                         # the blocking finding was given back to the model

    # ------------------------------------------------------------------ #
    # Basics
    # ------------------------------------------------------------------ #

    @property
    def enabled(self) -> bool:
        return self.level != OFF

    async def framework(self) -> Framework | None:
        if not self._framework_checked:
            self._framework_checked = True
            try:
                self._framework = await asyncio.to_thread(detect_framework, self.root, self.python, self.configured_command)
                if self._framework is not None:
                    self._framework.include_slow = self.level == THOROUGH      # integration / e2e suites too
                else:
                    self._no_framework = await asyncio.to_thread(no_framework_reason, self.root, self.python,
                                                                 self.configured_command)
            except Exception as exc:
                logger.warning("Test framework not detected: %s", exc)
        return self._framework

    def relative(self, path: Path | str) -> str | None:
        try:
            return Path(path).resolve().relative_to(self.root).as_posix()
        except (ValueError, OSError):
            return None

    def snapshot(self, path: Path) -> None:
        """Remembers the content of a file before its first edit of the turn (fallback of the restore point)."""
        resolved = Path(path).resolve()
        if resolved in self._snapshots or self.relative(resolved) is None:
            return
        try:
            self._snapshots[resolved] = resolved.read_text(encoding="utf-8") if resolved.is_file() else None
        except (OSError, UnicodeDecodeError):
            pass

    def originals(self) -> dict[Path, str | None]:
        """Original content of every file changed in the turn (restore point first, own snapshots as fallback)."""
        result = dict(self._snapshots)
        if self.checkpoints is not None and self.conversation_id:
            try:
                for path, original in self.checkpoints.turn_changes(self.conversation_id):
                    result[Path(path).resolve()] = original
            except Exception as exc:
                logger.info("Restore point not readable: %s", exc)
        result.update(self._command_originals)       # a restore point taken after a command holds the changed file
        changed = {(self.root / c).resolve() for c in self.changed}
        return {path: original for path, original in result.items() if path in changed}

    def turn_changes(self) -> TurnChanges:
        changes = TurnChanges.from_originals(self.root, self.originals())
        for group in (changes.tests, changes.sources, changes.others):
            for relative, original in list(group.items()):
                path = self.root / relative
                current = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
                if current == original:
                    group.pop(relative)                    # edited and put back: not a change
        return changes

    async def _status(self, text: str) -> None:
        if self.status is not None:
            try:
                await self.status(text)
            except Exception as exc:
                logger.debug("Verification status update failed: %s", exc)

    # ------------------------------------------------------------------ #
    # Hooks called by the agent loop
    # ------------------------------------------------------------------ #

    async def before_edit(self, paths: list[Path]) -> VerificationReport | None:
        """
        Called before edit tools run: snapshots the originals and runs the baseline once (standard, thorough; light
        too with light_baseline).
        """
        await self.settle_early_baseline()
        for path in paths:
            self.snapshot(path)
        if not self.baseline_due():
            return None
        return await self.run_baseline([p for p in (self.relative(p) for p in paths) if p])

    def baseline_due(self) -> bool:
        """The baseline still has to run at this level (standard, thorough; light too with light_baseline)."""
        levels = (STANDARD, THOROUGH, LIGHT) if self.light_baseline else (STANDARD, THOROUGH)
        return self.enabled and self.level in levels and self.baseline_state == "pending"

    def start_early_baseline(self) -> bool:
        """The baseline started now in the background, on the unchanged project (early_baseline.py)."""
        if self._early_baseline is not None or not self.baseline_due():
            return False
        self._early_baseline = asyncio.ensure_future(self.run_baseline([], early=True))
        return True

    @property
    def early_baseline_running(self) -> bool:
        return self._early_baseline is not None

    async def settle_early_baseline(self) -> None:
        """Waits for the early baseline (a failure leaves it pending: the first edit runs it as before)."""
        task, self._early_baseline = self._early_baseline, None
        if task is None:
            return
        try:
            await task
        except asyncio.CancelledError:
            if not task.cancelled():
                raise                                         # this turn was stopped, not only the baseline
        except Exception as exc:
            logger.warning("Early baseline failed: %s", exc)

    def stop_early_baseline(self) -> None:
        """Cancels a baseline still running (the turn ended without an edit); it stays pending."""
        task, self._early_baseline = self._early_baseline, None
        if task is not None and not task.done():
            task.cancel()

    def note_edit(self, path: Path) -> None:
        relative = self.relative(path)
        if relative is None:
            return
        _drop_cached_bytecode(Path(path))
        self.generation += 1
        self.evidence.generation = self.generation
        if relative not in self.changed:
            self.changed.append(relative)
        self._changed_since_impact.add(relative)
        self._changed_since_static.add(relative)
        self.command_watch.refresh(relative)

    def note_command_changes(self, paths: list[str], known: dict[str, str | None]) -> None:
        """Files changed by a command, with their originals when known (command_changes.py): edits of the turn."""
        for relative in paths:
            path = (self.root / relative).resolve()
            if relative in known and relative not in self.changed and path not in self._snapshots:
                self._command_originals[path] = known[relative]
            self.note_edit(self.root / relative)
        if self.baseline_state == "pending":
            # measured now it would call the command's own damage "already failing": the original copy decides instead
            self.baseline_state = "skipped"

    def note_run(self, record: RunRecord) -> RunRecord:
        """A run made outside the session (run_tests tool, shell): recorded; a fresh test run satisfies the debounce."""
        record.edit_generation = self.generation
        record.changed_files = list(self.changed)
        self.evidence.record(record)
        if record.kind == "test" and not record.in_copy:
            self._impact_generation = self.generation
            self._changed_since_impact.clear()
            self._track_failures(record)
        return record

    def _track_failures(self, record: RunRecord) -> None:
        if record.source == "baseline" or record.in_copy or record.timed_out:
            return
        self._turn_failures.update(i for i in record.failing() if i not in self.evidence.baseline_failures)
        if record.source != "flaky_rerun":                    # passing alone is not passing with the others
            self._turn_failures.difference_update(record.passed)

    @property
    def impact_due(self) -> bool:
        return self.enabled and self.generation > self._impact_generation and bool(self._changed_since_impact)

    def classify_ids(self, test_ids: list[str]) -> dict[str, str]:
        """test id -> pre_existing | new_test | regression | unknown (classification.py: baseline + the turn's tests)."""
        return {test_id: self._classify(test_id, self._new_test_ids()) for test_id in test_ids}

    # ------------------------------------------------------------------ #

    def _skip(self, report: VerificationReport, reason: str) -> None:
        report.skipped.append(reason)
        self.evidence.note_skipped(reason)

    def _finish(self, report: VerificationReport, started: float) -> VerificationReport:
        report.duration_s = time.monotonic() - started
        self.reports.append(report)
        self.last_report = report
        return report

    def cleanup(self) -> None:
        self.stop_early_baseline()
        if self._own_work_dir:
            shutil.rmtree(self.work_dir, ignore_errors=True)
        else:
            shutil.rmtree(self.work_dir / "artifacts", ignore_errors=True)
            shutil.rmtree(self.work_dir / "original", ignore_errors=True)
            shutil.rmtree(self.work_dir / "security", ignore_errors=True)
            shutil.rmtree(self.work_dir / "mutation-copy", ignore_errors=True)


def _drop_cached_bytecode(path: Path) -> None:
    """An edited module's cached bytecode (__pycache__/<name>.*.pyc) is removed: Python checks a .pyc against the
    source's size and its mtime in whole seconds, so an edit of the same size within the same second would run the
    OLD code in the next test run or app launch. Python writes it again on the next import; nothing else is touched."""
    if path.suffix != ".py":
        return
    try:
        for cached in (path.parent / "__pycache__").glob(f"{path.stem}.*.pyc"):
            cached.unlink(missing_ok=True)
    except OSError:
        pass
