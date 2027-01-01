"""
run_tests tool: runs the project's tests and returns a compact summary
(see coding/test_runner.py). The tests run in the sandbox: they can
write only in the open project and in the working folder of the chat.

Every run also produces a RunRecord with the per-test ids (`result.test_record`, `result.test_root`): the agent
loop adds it to the evidence of the turn (engine/coding/verification). When the turn measured a baseline, the
failures that were already failing before the changes are marked as such in the output.

agent.test_rerun_cache: the same command and target again, with no file of the project changed since the last run,
is answered from the last result with one line saying so (test_rerun_cache.py), without running the tests; no new
evidence record (the previous run already is the one after the last edit).

A turn with a time budget from its caller (engine/agents/strategy/turn_deadline.py): the run may take half of
what is left, never the closing step's time. A run stopped there is "Tests not finished", neither
passed nor failed: no failing test is named, its record counts as not run, nothing is cached.
"""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING

from engine.coding.analysis.output_digest import smart_truncate, terminal_safe_text
from engine.coding.workspace.paths import display_path
from engine.coding.workspace.scratch import SCRATCH_FOLDER
from engine.core.i18n import msg
from engine.core.platform.os_support import shell_argv
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.sandbox.core import PURPOSE_TESTS, plan_for, run_sandboxed, warm_tests
from engine.core.service_views import SettingsView

if TYPE_CHECKING:                                         # the agent loop imports this module for the tool's name only: what
    from engine.coding.strategies.test_runner import NoTests, TestPlan, TestSummary    # runs tests is loaded by a run

logger = logging.getLogger(__name__)

TEST_TIMEOUT_S = 900
# The tool's public name (its ToolDefinition name). Code that reads a test run's outcome by the call's name (the agent
# loop's test state, engine/agents/loop/progress.py) imports this
# constant, so a rename cannot silently stop that evidence
RUN_TESTS_TOOL = "run_tests"


class RunTestsTool(Tool):
    name = RUN_TESTS_TOOL
    path_scope = "shell"
    default_path = "."
    group = "code"
    description = (
        "Runs the project's tests (pytest, npm/node, go, cargo, Maven, Gradle, dotnet, ctest/make, phpunit, rspec, "
        "julia, Bazel, mix, swift, dart, deno, bun: detected) in the sandbox: how many pass and each failure's test, "
        "location and message. After every important change."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "target": {"type": "string", "description": "File, folder or test id (omitted: all)"},
            "path": {"type": "string", "default": ".", "description": "Project folder"},
        },
    }

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.analysis import start_errors
        from engine.coding.strategies import test_targets
        from engine.coding.strategies.test_runner import (NoTests, add_captured, no_tests_advice, summarize_junit,
                                                          summarize_output)
        from engine.coding.workspace.paths import resolve_code_path

        given = str(arguments.get("path") or ".")
        root = resolve_code_path(given.split("::", 1)[0], context)
        if root.is_file() and not str(arguments.get("target") or "").strip():
            # a test file (or file::test) given as the folder ("folder does not exist: tests/test_core.py" before): the
            # project's folder runs it as the target
            folder = Path(getattr(context, "code_root", None) or root.parent)
            if folder not in root.parents:
                folder = root.parent
            arguments = {**arguments, "target": str(root.relative_to(folder)) + given[len(given.split("::", 1)[0]):]}
            root = folder
        if not root.is_dir():
            return ToolResult.failure(f"folder does not exist: {root}")
        services: SettingsView = context.services
        settings = services.settings.agent
        junit_file = context.workspace / "scripts" / "last_tests.xml"
        junit_file.unlink(missing_ok=True)
        target = chat_test_target(str(arguments.get("target") or "").strip(), root, context)
        why, asked = NoTests(), root
        plan, root, target = _plan(root, target, settings, junit_file, why)
        if not plan:
            if why.reason:
                return ToolResult.failure(f"no tests can run in {display_path(root, context)}: {why.reason}")
            return ToolResult.failure(f"no tests recognized in {display_path(root, context)}: {no_tests_advice(root)}")
        from engine.tools.code import test_rerun_cache as rerun_cache
        cache_key = (str(root), tuple(plan.command), target, _outside_stamp(root, target)) \
            if rerun_cache.enabled(settings) else None
        cached = rerun_cache.lookup(context.conversation_id, cache_key, root) if cache_key is not None else None
        if cached is not None:                               # nothing changed since the last run: the same result
            return ToolResult(rerun_cache.repeat_output(cached), ok=cached.ok)
        from engine.agents.strategy import turn_deadline
        limit = turn_deadline.limit(context, TEST_TIMEOUT_S, share=turn_deadline.TESTS_SHARE)
        if limit.too_short:
            return _proves_nothing(turn_deadline.not_started("Tests", context))
        await context.status(msg("Running the tests ({framework})", framework=plan.framework))
        writable = [root] + ([context.project_root] if context.project_root else [])
        # Task sandbox: network off unless the project needs it (agent.sandbox_network_projects / project grant)
        sandbox = plan_for(context, purpose=PURPOSE_TESTS, writable=writable, cwd=root, timeout_s=limit.seconds)
        from engine.security.guards.deletion_runtime import net_guard, open_net
        net, refusal = await open_net(self, arguments, context, sandbox)    # deletion snapshot of the user's trees
        if refusal:
            return refusal
        started = time.monotonic()
        async with net_guard(net):                      # settled also when the run fails or is stopped
            run = await run_sandboxed(sandbox, plan.command, root, limit.seconds,
                                      extra_env={"PYTHONPATH": str(root), **plan.env}, workspace=context.workspace,
                                      dependency_root=root, label=" ".join(plan.command)[:200],
                                      warm=warm_tests.enabled(settings))
        if net is not None:
            run.deletion_note = await net.settle()      # files the tests deleted without consent are put back
        code, output = run.code, run.output + (f"\n{run.note()}" if run.note() else "")
        elapsed = time.monotonic() - started
        output = terminal_safe_text(output)                 # colours/cursor escapes are noise for the model
        if limit.cut(code, run.output):
            return _cut_run(plan, target, root, output, elapsed, turn_deadline.stopped_text(limit, context, "Tests"))
        if plan.adapter is not None:
            result = self._adapter_result(plan, target, root, code, output, elapsed, context)
        else:
            summary = summarize_junit(junit_file, root) if plan.junit_file \
                else _parsed_summary(plan.framework, code, output, root)
            if summary is None or (plan.junit_file and code not in (0, 1)
                                   and summary.passed + summary.failed + summary.errors == 0):
                summary = summarize_output(plan.framework, code, output)
                if plan.framework in ("node", "npm") and not summary.passed and not summary.failed and code != 0:
                    summary.failures = [start_errors.report(output)]     # a script that stopped: no per-test result
                if code not in (0, 1) and plan.framework == "pytest":
                    # Collection error (import, syntax): the output itself is the diagnosis
                    summary.failures = [smart_truncate(output, 3000)]
            if plan.framework == "pytest" and not summary.ok:
                add_captured(summary, output)
            if test_targets.nothing_ran(plan.framework, summary, output, target, plan.command):
                return _proves_nothing(test_targets.no_match_text(plan.framework, root, target))
            record = _evidence_record(plan, target, root, code, output, junit_file, summary, elapsed)
            text = self._text(summary, target, root, record, context)
            result = ToolResult(text, ok=summary.ok)
            result.test_record = record                     # read by the agent loop (verification evidence)
            result.test_root = root
        if root != asked:
            result.output += f"\nRun in the folder {root.relative_to(asked).as_posix()}: the files above are named from there."
        if cache_key is not None and code != -1:            # a run that timed out is never served again
            rerun_cache.store(context.conversation_id, cache_key, root, result.output, result.ok)
        return result

    @staticmethod
    def _text(summary: TestSummary, target: str, root: Path, record, context: ToolContext) -> str:
        """The result as the model reads it: paths as read_file takes them (from the project's folder)."""
        from engine.coding.analysis import start_errors
        from engine.coding.strategies.test_runner import format_summary

        project = Path(getattr(context, "code_root", None) or root)
        text = format_summary(summary) + _target_line(target) + _baseline_note(context, root, record)
        return start_errors.short_paths(text, project if root.is_relative_to(project) else None, root)

    def _adapter_result(self, plan, target: str, root: Path, code: int, output: str, elapsed: float,
                        context: ToolContext) -> ToolResult:
        """Run of a build_adapters framework: per-test results parsed from its own reports."""
        from engine.coding.analysis import start_errors
        from engine.coding.strategies import test_targets
        from engine.coding.strategies.test_runner import summary_from_outcome
        from engine.coding.verification.frameworks import parse_outcome

        outcome = parse_outcome(plan.adapter, code, output, plan.report, root)
        summary = summary_from_outcome(plan.framework, outcome, code, output)
        if code != 0 and all(test_id.startswith("[run]::") for test_id in outcome.statuses):    # it broke before its tests
            summary.failures = [start_errors.report(output)]
        if test_targets.nothing_ran(plan.framework, summary, output, target):
            return _proves_nothing(test_targets.no_match_text(plan.framework, root, target))
        record = _evidence_record(plan, target, root, code, output, None, summary, elapsed, outcome)
        text = self._text(summary, target, root, record, context)
        result = ToolResult(text, ok=summary.ok)
        result.test_record = record
        result.test_root = root
        return result


def _proves_nothing(text: str) -> ToolResult:
    """No verdict on the code: the loop's test state and the lessons leave it out (progress.tests_ran)."""
    result = ToolResult(text, ok=False)
    result.proves_nothing = True
    return result


def _cut_run(plan: TestPlan, target: str, root: Path, output: str, elapsed: float, stopped: str) -> ToolResult:
    """A run stopped by the time limit of the turn: no pass, no failure, no test named as failing."""
    from engine.agents.strategy.turn_deadline import NOT_FINISHED
    from engine.coding.verification.evidence import RunRecord

    printed = output.partition("--- output before the timeout ---")[2].strip()
    result = _proves_nothing(f"{stopped}{_target_line(target)}"
                             + (f"\nLast output before it was stopped:\n{smart_truncate(printed, 1500)}" if printed else ""))
    result.test_record = RunRecord(kind="test", source="run_tests", command=" ".join(plan.command), exit_code=-1,
                                   framework=plan.framework, selection=[target] if target else [], full_suite=not target,
                                   duration_s=round(elapsed, 3), timed_out=True, note=NOT_FINISHED)
    result.test_root = root
    return result


def _plan(root: Path, target: str, settings, junit_file: Path, why: NoTests) -> tuple[TestPlan | None, Path, str]:
    """The run, in the project below root the target belongs to when root's own runner cannot take it."""
    from engine.coding.strategies import test_projects
    from engine.coding.strategies.test_runner import plan_tests

    python = str(settings.python_executable)
    plan = plan_tests(root, target, python, junit_file, why) or _configured_plan(root, settings)
    if plan is not None and not test_projects.other_language(plan.framework, target):
        return plan, root, target
    inside = test_projects.project_of(root, target)
    if inside is None and plan is None and not target and not why.reason:
        folders = test_projects.subprojects(root)
        if len(folders) == 1:
            inside = root / folders[0], ""
        elif folders:
            why.reason = test_projects.where_to_run(folders)
    moved = plan_tests(*inside, python, junit_file, why) if inside is not None else None
    return (moved, *inside) if moved is not None else (plan, root, target)


def _configured_plan(root: Path, settings) -> TestPlan | None:
    """The owner's command for a project with no recognized framework: CarlEgid.md or agent.verification_command."""
    from engine.coding.strategies.test_runner import TestPlan
    from engine.coding.verification.frameworks.detection import configured_command

    command = configured_command(root, str(getattr(settings, "verification_command", "") or ""))
    return TestPlan("command", shell_argv(command)) if command else None


def chat_test_target(target: str, root: Path, context: ToolContext) -> str:
    """
    A test file in the chat's folder made runnable: task 03 wrote 5 test files in the working folder, then 12 runner
    scripts of 2.3 KB because run_tests looked only in the project. The target becomes absolute; the rest is untouched.
    """
    file, separator, test = target.partition("::")
    scratch = str(context.workspace / SCRATCH_FOLDER)
    file = re.sub(r"\$\{?CARLEGID_SCRATCH\}?", lambda _: scratch, file)
    if file and not (root / file).exists():
        workspace = Path(context.workspace).resolve()
        found = (workspace / file).resolve()
        file = str(found) if found.is_file() and found.is_relative_to(workspace) else file
    return f"{file}{separator}{test}"


def _outside_stamp(root: Path, target: str) -> int:
    """The rerun cache fingerprints the project: a target file outside it counts with its own modification time."""
    from engine.coding.strategies.test_runner import outside_python_target

    if not outside_python_target(root, target):
        return 0
    try:
        return Path(target.partition("::")[0]).stat().st_mtime_ns
    except OSError:
        return 0


def _parsed_summary(framework: str, code: int, output: str, root: Path) -> TestSummary | None:
    """
    Go and cargo: the summary from the same per-test parser as the evidence record. The generic text one read "FAILED.
    3 passed" as 3 failed and kept only lines with FAIL or Error, so `want` and left/right were lost. A node --test run
    too, its message, expected and actual kept (test_evidence/failures.py). None: other runners.
    """
    if framework in ("node", "npm"):
        from engine.coding.assist.test_evidence.failures import node_summary
        return node_summary(framework, code, output, root)
    if framework not in ("go", "cargo"):
        return None
    from engine.coding.analysis import start_errors
    from engine.coding.strategies.test_runner import summary_from_outcome
    from engine.coding.verification.frameworks import tool_outcome

    outcome = tool_outcome(framework, code, output, None, root)
    summary = summary_from_outcome(framework, outcome, code, output)
    if not outcome.statuses and code != 0:                  # compile error: the output itself is the diagnosis
        summary.failures = [start_errors.report(output)]
    return summary


def _evidence_record(plan, target: str, root: Path, code: int, output: str, junit_file: Path | None,
                     summary: TestSummary, elapsed: float, outcome=None):
    """RunRecord of this run (None when the verification package cannot build it: never breaks the tool)."""
    try:
        from engine.coding.verification.evidence import RunRecord
        from engine.coding.verification.frameworks import ERROR, FAILED, PASSED, SKIPPED, tool_outcome

        if outcome is None:
            outcome = tool_outcome(plan.framework, code, output, junit_file if plan.junit_file else None, root)
        record = RunRecord(kind="test", source="run_tests", command=" ".join(plan.command), framework=plan.framework,
                           selection=[target] if target else [], full_suite=not target, passed=outcome.ids(PASSED),
                           failed=outcome.ids(FAILED), errored=outcome.ids(ERROR), skipped=outcome.ids(SKIPPED),
                           counts={"passed": summary.passed, "failed": summary.failed, "errors": summary.errors,
                                   "skipped": summary.skipped},
                           duration_s=round(elapsed, 3), exit_code=code, timed_out=code == -1)
        if not summary.ok and not record.failing():
            record.errored = [f"[run]::{plan.framework}"]     # failed without per-test ids (collection error, npm...)
        return record
    except Exception as exc:
        logger.warning("Test evidence not recorded: %s", exc)
        return None


def _target_line(target: str) -> str:
    """Scope of the run in its output: a targeted run is not evidence about the whole suite (claims.py)."""
    return f"\nTarget: {target}" if target else ""


def _baseline_note(context: ToolContext, root: Path, record) -> str:
    """Marks the failures that were already failing before the changes of the turn."""
    if record is None or not record.failing():
        return ""
    try:
        from engine.coding.verification.loop_hooks import session_for

        session = session_for(context)
        if session is None or session.root != root.resolve() or not session.evidence.baseline_failures:
            return ""
        old = [i for i in record.failing() if i in session.evidence.baseline_failures]
    except Exception:
        return ""
    if not old:
        return ""
    shown = ", ".join(old[:8]) + (f" (+{len(old) - 8} more)" if len(old) > 8 else "")
    new = len(record.failing()) - len(old)
    return (f"\n\nNote: {len(old)} of these failures were already failing BEFORE your changes (baseline): {shown}. "
            f"{new} failure(s) are new." if new else
            f"\n\nNote: all {len(old)} failures were already failing BEFORE your changes (baseline): {shown}.")
