"""MutationTester: the mutants of a change run against the tests."""

from __future__ import annotations

import asyncio
import shutil
import time
from pathlib import Path
from typing import Awaitable, Callable

from engine.coding.verification.check_status import timed_out
from engine.coding.verification.coverage import changed_lines
from engine.coding.verification.impact import is_test_file

from engine.coding.verification.mutation.common import (
    DEFAULT_BUDGET_S,
    DEFAULT_MAX_MUTANTS,
    ERROR,
    JS_SUFFIXES,
    KILLED,
    MIN_RUN_S,
    MutationReport,
    PY_SUFFIXES,
    SURVIVED,
    TIMEOUT,
    logger,
)
from engine.coding.verification.mutation.py_sites import python_mutants
from engine.coding.verification.mutation.js_sites import js_mutants
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.verification.mutation.common import Executor, Mutant


# --------------------------------------------------------------------------- #
# Generation for the turn
# --------------------------------------------------------------------------- #

def mutants_for(root: Path, changes: dict[str, str | None], limit: int = DEFAULT_MAX_MUTANTS,
                only_lines: dict[str, set[int]] | None = None) -> tuple[list[Mutant], int]:
    """
    (chosen mutants, how many were generated) for the changed source files: round robin over files, lines and
    operators so that a small cap still covers the whole change.
    """
    pools: list[list[Mutant]] = []
    for relative, original in changes.items():
        suffix = Path(relative).suffix.lower()
        if is_test_file(relative) or suffix not in PY_SUFFIXES | JS_SUFFIXES:
            continue
        try:
            current = (Path(root) / relative).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        lines = set(only_lines[relative]) if only_lines and relative in only_lines else set(changed_lines(original, current))
        if not lines:
            continue
        found = python_mutants(relative, current, lines) if suffix in PY_SUFFIXES else js_mutants(relative, current, lines)
        if found:
            pools.append(found)
    generated = sum(len(pool) for pool in pools)
    # interleave: one per (file, line, operator) group before a second one of the same group
    groups: dict[tuple[str, int, str], list[Mutant]] = {}
    for pool in pools:
        for mutant in pool:
            groups.setdefault((mutant.file, mutant.line, mutant.operator), []).append(mutant)
    chosen: list[Mutant] = []
    queues = list(groups.values())
    while queues and len(chosen) < limit:
        for queue in list(queues):
            if len(chosen) >= limit:
                break
            chosen.append(queue.pop(0))
            if not queue:
                queues.remove(queue)
    return chosen, generated


# --------------------------------------------------------------------------- #
# Running
# --------------------------------------------------------------------------- #

class MutationTester:
    def __init__(self, root: Path, framework, *, executor: Executor | None = None, work_dir: Path | None = None,
                 status: Callable[[str], Awaitable[None]] | None = None):
        self.root = Path(root).resolve()
        self.framework = framework
        self.executor = executor
        self.work_dir = Path(work_dir) if work_dir else self.root / ".carlegid-mutation"
        self.status = status
        self._runs = 0

    async def _execute(self, command: list[str], cwd: Path, timeout: float, env: dict[str, str]) -> tuple[int, str]:
        if self.executor is not None:
            return await self.executor(command, cwd, timeout, env)
        from engine.tools.code.execution import run_process
        return await run_process(command, cwd, timeout, extra_env=env)

    async def _run_tests(self, copy_root: Path, selection, timeout: float) -> tuple[str, float, list[str]]:
        """(passed | failed | timeout | error, seconds, failing ids) of the selected tests in the copy."""
        from engine.coding.verification.frameworks import parse_outcome, plan_run

        self._runs += 1
        artifacts = self.work_dir / "mutation-artifacts" / str(self._runs)
        planned = await asyncio.to_thread(plan_run, self.framework, copy_root, artifacts,
                                          files=None if selection.full else selection.files,
                                          packages=None if selection.full else selection.packages)
        if planned is None:
            return "error", 0.0, []
        environment = dict(planned.env)
        if self.framework.name == "cargo":
            environment["CARGO_TARGET_DIR"] = str(self.root / "target")
        started = time.monotonic()
        try:
            code, output = await self._execute(planned.command, copy_root, timeout, environment)
        except OSError as exc:                               # the test runner is missing: no verdict, never a pass
            logger.info("Mutation testing: the tests could not start: %s", exc)
            return "error", time.monotonic() - started, []
        seconds = time.monotonic() - started
        if timed_out(code, output):
            return "timeout", seconds, []
        outcome = parse_outcome(self.framework, code, output, planned.report_file, copy_root)
        failing = outcome.ids("failed") + outcome.ids("error")
        shutil.rmtree(artifacts, ignore_errors=True)
        if failing or code != 0:
            return "failed", seconds, failing
        if not outcome.ids("passed") and self.framework.name in ("pytest", "unittest", "jest", "vitest", "node"):
            return "error", seconds, []                      # nothing ran: no proof either way
        return "passed", seconds, []

    async def _editable_install(self, copy_root: Path, files: list[str]) -> bool:
        """True when the copy would import the real project (editable install): mutants would never be seen."""
        from engine.coding.verification.frameworks import python_env
        from engine.coding.verification.redgreen import python_probe_module

        if self.framework.name not in ("pytest", "unittest"):
            return False
        module = next((m for m in (python_probe_module(f) for f in files) if m), None)
        if not module:
            return False
        try:
            code, output = await self._execute([self.framework.python, "-c", f"import {module} as m; print(m.__file__)"],
                                               copy_root, 30, python_env(copy_root))
        except OSError:                                      # no interpreter: the test run says it cannot start
            return False
        location = output.strip().splitlines()[-1] if output.strip() else ""
        return code == 0 and bool(location) and not Path(location).resolve().is_relative_to(copy_root.resolve())

    async def run(self, changes: dict[str, str | None], *, max_mutants: int = DEFAULT_MAX_MUTANTS,
                  budget_s: float = DEFAULT_BUDGET_S, only_lines: dict[str, set[int]] | None = None,
                  selection=None) -> MutationReport:
        from engine.coding.verification.impact import select_tests
        from engine.coding.verification.redgreen import (
            WorktreeError,
            build_original_copy,
        )

        started = time.monotonic()
        report = MutationReport()

        def finish() -> MutationReport:
            report.duration_s = time.monotonic() - started
            return report

        mutants, report.generated = await asyncio.to_thread(mutants_for, self.root, changes, max_mutants, only_lines)
        if not mutants:
            report.not_run = "no mutable code on the changed lines (Python / JavaScript / TypeScript source files)"
            return finish()
        files = sorted({m.file for m in mutants})
        if selection is None:
            selection = await asyncio.to_thread(select_tests, self.root, files, self.framework.name,
                                                self.framework.go_module, self.framework)
        if selection.empty:
            report.not_run = f"no tests related to {', '.join(files[:4])}"
            return finish()
        report.tests = ["(whole suite)"] if selection.full else selection.items()
        destination = self.work_dir / "mutation-copy"
        try:
            await asyncio.to_thread(build_original_copy, self.root, destination, {})
        except (WorktreeError, OSError) as exc:
            shutil.rmtree(destination, ignore_errors=True)
            report.not_run = f"isolated copy not created: {exc}"
            return finish()
        try:
            if await self._editable_install(destination, files):
                report.not_run = ("the project is installed in its environment (editable install): an isolated copy "
                                  "would import the real code")
                return finish()
            remaining = budget_s - (time.monotonic() - started)
            if remaining < MIN_RUN_S * 2:
                report.not_run = "no time left in the verification budget"
                return finish()
            state, seconds, _ = await self._run_tests(destination, selection, min(remaining / 2, 300.0))
            if state != "passed":
                report.timed_out = state == "timeout"
                report.not_run = ("the related tests do not pass on the unmutated code" if state == "failed" else
                                  "the related tests did not finish in time" if state == "timeout" else
                                  "the related tests could not be run")
                return finish()
            per_mutant = max(MIN_RUN_S * 2, seconds * 3 + 5)
            for index, mutant in enumerate(mutants):
                remaining = budget_s - (time.monotonic() - started)
                if remaining < min(per_mutant, MIN_RUN_S * 2):
                    report.skipped = len(mutants) - index
                    break
                if self.status is not None and index % 5 == 0:
                    try:
                        from engine.core.i18n import msg
                        await self.status(msg("Verification: mutation testing ({done} of {total})", done=index,
                                              total=len(mutants)))
                    except Exception as exc:
                        logger.debug("Mutation testing status update failed: %s", exc)
                target = destination / mutant.file
                original = target.read_text(encoding="utf-8")
                try:
                    target.write_text(mutant.source, encoding="utf-8")
                    state, mutant.seconds, _ = await self._run_tests(destination, selection, min(per_mutant, remaining))
                finally:
                    target.write_text(original, encoding="utf-8")
                mutant.status = {"failed": KILLED, "timeout": TIMEOUT, "passed": SURVIVED}.get(state, ERROR)
                report.mutants.append(mutant)
        finally:
            shutil.rmtree(destination, ignore_errors=True)
            shutil.rmtree(self.work_dir / "mutation-artifacts", ignore_errors=True)
        return finish()
