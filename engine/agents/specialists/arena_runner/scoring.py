"""Scoring attempts: tests, reproduction, lint, cross-validation, the critic and the pairwise judge."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import TYPE_CHECKING

from engine.coding.strategies.arena import (
    ArenaRecord, AttemptResult, tests_words,
)
from engine.coding.analysis.diagnostics import MAX_DIAGNOSTIC_LINES, diagnose_file
from engine.coding.workspace.worktrees import FileChange, Worktree
from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext

if TYPE_CHECKING:
    pass

from engine.agents.specialists.arena_runner.common import (
    CROSS_SLOT_OFFSET,
    JUDGE_PROMPT,
    MAX_CROSS_TEST_FILES,
    MAX_JUDGE_DIFF_CHARS,
    PAIRWISE_PROMPT,
    TEST_TIMEOUT_S,
    logger,
)
from engine.agents.specialists.arena_runner.worktrees import (
    IsolatedServices,
    _work_context,
    worktree_manager,
    write_changes,
)
from engine.core.service_views import ModelAccess, TurnServices


# --------------------------------------------------------------------------- #
# Scoring
# --------------------------------------------------------------------------- #

def parse_test_outcome(output: str, exit_code: int | None = None) -> tuple[int, int, int, bool]:
    """
    (passed, failed, errors, uncounted) from the run_tests summary or from a raw test output (engine/coding/verification/
    run_counts.py, the parser of the evidence log). A run that executed no test ("0 tests collected", "no tests ran",
    cargo "running 0 tests", go "[no test files]", explicit zero counts, pytest's exit code 5) is (0, 0, 0), no
    evidence, by the same rule as the evidence log (no_test_evidence). Without any count, a raw command with exit
    code 0 is uncounted (0, 0, 0, True): it succeeded, how many tests ran is unknown, and no pass is invented (E001);
    a failing one is one failure.
    """
    from engine.coding.verification.run_counts import declares_no_tests, executed, no_test_evidence, run_counts

    counts = run_counts(output)
    passed, failed, errors = (int(counts.get(key) or 0) for key in ("passed", "failed", "errors"))
    if not executed(counts):
        empty = no_test_evidence(0, exit_code, "pytest" if exit_code == 5 else "", counted=bool(counts),
                                 skipped=bool(counts.get("skipped")), declared=declares_no_tests(output))
        if empty or exit_code is None:
            return 0, 0, 0, False             # no test ran: neither a pass nor a failure
        return (0, 0, 0, True) if exit_code == 0 else (0, 1, 0, False)
    if exit_code not in (None, 0) and not (failed or errors):
        errors = 1
    return passed, failed, errors, False


def parse_test_counts(output: str, exit_code: int | None = None) -> tuple[int, int, int]:
    """(passed, failed, errors) of parse_test_outcome: an uncounted success is (0, 0, 0)."""
    return parse_test_outcome(output, exit_code)[:3]


async def run_worktree_tests(context: ToolContext, root: Path, test_command: str, test_target: str) -> dict | None:
    """Tests in the worktree: {passed, failed, errors, output, failing_names, command, timed_out}; None when the
    project has no recognisable tests."""
    if test_command:
        from engine.coding.verification.run_counts import failing_names
        from engine.core.platform.os_support import sandboxed_shell_argv
        from engine.tools.code.execution import run_process
        from engine.sandbox.core import PURPOSE_TESTS, plan_for

        # The plan's environment drops the secret-looking variables also when bubblewrap is missing (limits only).
        plan = plan_for(context, purpose=PURPOSE_TESTS, writable=[root], cwd=root, include_project=False)
        # The test command (chosen by the model for team_task / the arena) runs with no dialog of its own: one that
        # would delete the user's files is refused, and the user's trees are snapshotted while it runs (security/)
        from engine.security.guards.deletion_runtime import internal_refusal, open_internal
        refusal = await asyncio.to_thread(internal_refusal, context, test_command, root)
        if refusal:
            return {"passed": 0, "failed": 0, "errors": 1, "output": refusal}
        plan.net_done = True
        net = await asyncio.to_thread(open_internal, context, plan)
        command = sandboxed_shell_argv(plan.prefix, test_command)        # [*prefix, "/bin/bash", "-c", ...]
        try:
            code, output = await run_process(command, root, TEST_TIMEOUT_S, extra_env={"PYTHONPATH": str(root)},
                                             base_env=plan.environment())
        finally:
            note = await net.settle() if net is not None else ""
        if note:
            output = f"{output}\n{note}"
        passed, failed, errors, uncounted = parse_test_outcome(output, code)
        return {"passed": passed, "failed": failed, "errors": errors, "uncounted": uncounted, "output": output[-3000:],
                "failing_names": failing_names(output, failed + errors), "command": test_command[:300],
                "timed_out": code == -1 and output.startswith("Timed out"), **_printed_names(output, passed)}
    from engine.agents.loop.invoke import ORIGIN_INTERNAL, invoke_tool    # a model-chosen target: the checked path
    from engine.coding.verification.run_counts import result_failing_names
    from engine.tools.code.tests import RUN_TESTS_TOOL, RunTestsTool
    result = await invoke_tool(context.services, context, RUN_TESTS_TOOL, {"path": str(root), "target": test_target},
                               ORIGIN_INTERNAL, tool=RunTestsTool())
    if "no tests recognized" in result.output:
        return None
    passed, failed, errors = parse_test_counts(result.output)
    if getattr(result, "proves_nothing", False):         # stopped by the turn's time budget: neither passed nor failed
        return {"passed": 0, "failed": 0, "errors": 0, "output": result.output[-3000:], "failing_names": [],
                "command": "", "timed_out": True, "proves_nothing": True}
    errors += int(not (passed or failed or errors) and not result.ok)    # nothing counted and a failure: one error
    record = getattr(result, "test_record", None)          # the evidence log's record: its command and timeout
    from engine.coding.verification.same_test import outcomes
    ids = outcomes(record) if record is not None else None      # the evidence record's per-test ids, else the text
    named = {"passed_names": [i for i, state in ids.items() if state == "passed"],
             "skipped_names": [i for i, state in ids.items() if state == "skipped"]} if ids \
        else _printed_names(result.output, passed)
    return {"passed": passed, "failed": failed, "errors": errors, "output": result.output[-3000:],
            "failing_names": result_failing_names(result, failed + errors),
            "command": str(getattr(record, "command", "") or "")[:300],
            "timed_out": bool(getattr(record, "timed_out", False)), **named}


def _printed_names(output: str, passed: int) -> dict:
    """passed_names / skipped_names of a run that only printed its tests (None when it did not name the passing
    ones): the identity of each test, for the same-test rule (engine/coding/verification/same_test.py)."""
    from engine.coding.verification.same_test import names_in

    found = names_in(output)
    passing = [name for name, outcome in found.items() if outcome == "passed"]
    return {"passed_names": passing if passing or not passed else None,
            "skipped_names": [name for name, outcome in found.items() if outcome == "skipped"]}


def reproduction_passed(result: dict | None, tests: list[str] | None) -> bool:
    """The reproduction test passed on an attempt: each of ITS tests (the confirmed reproduction's names, else every
    test the run named) ran and passed; one skipped, missing or failing, or a run that names no test, is no pass."""
    from engine.coding.analysis.reproduction import outcome_passed
    from engine.coding.verification import same_test

    if not result or not outcome_passed(result["passed"], result["failed"], result["errors"]):
        return False
    now = same_test.outcomes(result) or {}
    wanted = list(tests or [])
    if not any(same_test.seen(name, now) for name in wanted):
        wanted = list(now)                  # names in another form than the run's ids: every test the run named
    return bool(wanted) and same_test.proven(same_test.fates(wanted, result))


async def score_reproduction(context: ToolContext, work_context: ToolContext, root: Path, record: ArenaRecord,
                             attempt: AttemptResult) -> None:
    """Bug task with a confirmed reproduction test (engine/coding/analysis/reproduction.py): it must pass on the attempt."""
    from engine.coding.analysis.reproduction import current_test, materialize

    test = current_test(context)
    if test is None:
        return
    try:
        target = await asyncio.to_thread(materialize, test, root, Path(record.project_root))
        result = await run_worktree_tests(work_context, root, "", target)
    except asyncio.CancelledError:
        raise
    except Exception as exc:                      # scoring help: the other scores remain
        logger.warning("Reproduction test not run on attempt %s: %s", attempt.number, exc)
        return
    if result is None:
        return
    attempt.repro_ran, attempt.repro_test = True, test.path
    attempt.repro_passed = reproduction_passed(result, list(getattr(test, "tests", None) or []))


async def judge_attempt(context: ToolContext, task: str, attempt: AttemptResult) -> None:
    """Short judgement of the model on the diff (rating 1-10 + summary). Failures leave it empty."""
    if not attempt.diff:
        return
    tests = tests_words(attempt)
    prompt = JUDGE_PROMPT.format(task=task[:3000], tests=tests, diff=attempt.diff[:MAX_JUDGE_DIFF_CHARS])
    services: ModelAccess = context.services
    try:
        reply = await services.ollama.chat(context.model_name, [{"role": "user", "content": prompt}], think=False,
                                           options={"temperature": 0.1, "seed": 7})
    except Exception as exc:                      # the judgement is optional: the other scores are enough
        logger.warning("Arena judge not available: %s", exc)
        return
    text = reply.get("content", "") if isinstance(reply, dict) else str(reply)
    rating = re.search(r"RATING:\s*(\d+)", text, re.IGNORECASE)
    summary = re.search(r"SUMMARY:\s*(.+)", text, re.IGNORECASE | re.DOTALL)
    if rating:
        attempt.judge_rating = min(max(int(rating.group(1)), 1), 10)
    attempt.judge_summary = (summary.group(1) if summary else text).strip()[:500]


async def lint_changes(worktree: Worktree, attempt: AttemptResult, project_root: Path | None = None,
                       settings=None) -> None:
    """
    The critical diagnostics of the changed files (lint_errors: the score's lint part) and their SERIOUS findings
    next to the same files before the attempts (serious_lint / serious_lint_before: the mandatory criterion of
    arena.eligibility_problem; only the files checked on both sides, None when none was). eslint with the project's
    configuration on both sides when the project has one (project_root).
    """
    from engine.coding.analysis import serious_lint

    notes: list[str] = []
    before: list = []
    after: list = []
    compared = False
    contents = {change["path"]: change for change in attempt.changes}
    for item in attempt.files:
        if item["status"] == "deleted":
            continue
        problems = await diagnose_file(worktree.path / item["path"], limit=None)
        notes += problems[:MAX_DIAGNOSTIC_LINES]
        change = contents.get(item["path"]) or {}
        try:
            base, scan = await serious_lint.compare_change(
                item["path"], change.get("before"), serious_lint.serious_from_diagnostics(item["path"], problems),
                project_root, change.get("after"), settings)
        except (OSError, ValueError) as exc:
            logger.warning("Serious lint of %s not compared: %s", item["path"], exc)
            continue
        if base.checked and scan.checked:
            compared = True
            before += serious_lint.to_json(base.findings)
            after += serious_lint.to_json(scan.findings)
    attempt.lint_errors = len(notes)
    attempt.lint_notes = notes[:8]
    attempt.serious_lint_before, attempt.serious_lint = (before, after) if compared else (None, None)


async def score_worktree(context: ToolContext, work_context: ToolContext, worktree: Worktree, record: ArenaRecord,
                         attempt: AttemptResult, test_command: str = "", test_target: str = "") -> None:
    """Tests, lint of the changed files and the reproduction test of one attempt, in its worktree."""
    tests = await run_worktree_tests(work_context, worktree.path, test_command, test_target)
    if tests is not None:
        attempt.tests_ran = True
        attempt.tests_passed, attempt.tests_failed, attempt.tests_errors = (
            tests["passed"], tests["failed"], tests["errors"])
        attempt.tests_uncounted = bool(tests.get("uncounted"))
        attempt.failing_names = tests.get("failing_names")
    root = getattr(record, "project_root", None)
    await lint_changes(worktree, attempt, Path(root) if root else None,
                       getattr(getattr(context, "services", None), "settings", None))
    await score_reproduction(context, work_context, worktree.path, record, attempt)


# --------------------------------------------------------------------------- #
# Hybrid verifier: cross tests, critic model, pairwise judge, automatic pick
# --------------------------------------------------------------------------- #

def generated_tests(attempt: AttemptResult) -> list[FileChange]:
    """Test files an attempt added or changed (they encode its understanding of the task)."""
    from engine.coding.analysis.localization import is_test_path
    return [change for change in attempt.file_changes() if change.after is not None and is_test_path(change.path)]


async def cross_validate(context: ToolContext, record: ArenaRecord, base_changes: list[FileChange] | None = None) -> int:
    """
    Runs the tests written by the OTHER attempts on every attempt, each in a fresh copy of the project. Returns the
    number of attempts checked. The copies are removed; a failure leaves the attempt without this signal.
    """
    services: TurnServices = context.services
    usable = [a for a in record.attempts if a.changes]
    written = {a.number: generated_tests(a) for a in usable}
    if len(usable) < 2 or not any(written.values()):
        return 0
    manager = worktree_manager(services)
    checked = 0
    for attempt in usable:
        others = [change for number, tests in written.items() if number != attempt.number for change in tests]
        own = {change.path for change in written.get(attempt.number, [])}
        if not others:
            continue
        await context.status(msg("Arena: running the other attempts' tests on attempt {number}", number=attempt.number))
        worktree = await manager.create(Path(record.project_root), record.id, CROSS_SLOT_OFFSET + attempt.number,
                                        context=context)
        work_context = _work_context(context, IsolatedServices(services), worktree.path)
        try:
            if base_changes:
                await asyncio.to_thread(write_changes, worktree.path, base_changes, before=True)
            await asyncio.to_thread(write_changes, worktree.path, attempt.file_changes())
            targets: list[str] = []
            for index, change in enumerate(others[:MAX_CROSS_TEST_FILES]):
                path = Path(change.path)
                if change.path in own or path.as_posix() in targets:     # same name as another test: keep both
                    path = path.with_name(f"{path.stem}_x{index}{path.suffix}")
                (worktree.path / path).parent.mkdir(parents=True, exist_ok=True)
                (worktree.path / path).write_text(change.after or "", encoding="utf-8")
                targets.append(path.as_posix())
            passed = failed = 0
            for target in targets:
                result = await run_worktree_tests(work_context, worktree.path, "", target)
                if result is None:
                    continue
                passed += result["passed"]
                failed += result["failed"] + result["errors"]
            if passed or failed:
                attempt.cross_ran, attempt.cross_passed, attempt.cross_failed = True, passed, failed
                checked += 1
        except asyncio.CancelledError:
            raise
        except Exception as exc:                  # one signal among others: the attempt keeps its other scores
            logger.warning("Cross tests not run on attempt %s: %s", attempt.number, exc)
        finally:
            await manager.remove(worktree)
    return checked


async def critic_model(services: ModelAccess) -> str:
    """The local critic model of agent.arena_critic_model when it is installed ("" otherwise: never pulled)."""
    name = str(getattr(services.settings.agent, "arena_critic_model", "") or "").strip()
    if not name:
        return ""
    try:
        info = await services.models.get(name)
    except Exception as exc:
        logger.debug("Critic model not checked: %s", exc)
        return ""
    if info is None:
        logger.info("Arena critic model %s is not installed: ignored (ollama pull %s to use it)", name, name)
        return ""
    return name


async def critic_rate(context: ToolContext, model: str, task: str, attempt: AttemptResult) -> None:
    """Rating 1-10 of the local critic model (same prompt as the judge)."""
    tests = tests_words(attempt)
    prompt = JUDGE_PROMPT.format(task=task[:3000], tests=tests, diff=attempt.diff[:MAX_JUDGE_DIFF_CHARS])
    services: ModelAccess = context.services
    try:
        reply = await services.ollama.chat(model, [{"role": "user", "content": prompt}], think=False,
                                           options={"temperature": 0.0, "seed": 11})
    except Exception as exc:
        logger.warning("Arena critic not available: %s", exc)
        return
    text = reply.get("content", "") if isinstance(reply, dict) else str(reply)
    rating = re.search(r"RATING:\s*(\d+)", text, re.IGNORECASE) or re.search(r"\b(10|[1-9])\s*/\s*10\b", text)
    if rating:
        attempt.critic_rating = min(max(int(rating.group(1)), 1), 10)


def _facts(attempt: AttemptResult) -> str:
    parts = [tests_words(attempt)]
    if attempt.repro_ran:
        parts.append(f"reproduction test {'passes' if attempt.repro_passed else 'fails'}")
    if attempt.cross_ran:
        parts.append(f"other attempts' tests {attempt.cross_passed}/{attempt.cross_passed + attempt.cross_failed}")
    parts.append(f"{attempt.diff_lines} diff lines")
    return ", ".join(parts)


async def pairwise_judge(context: ToolContext, record: ArenaRecord, first: AttemptResult,
                         second: AttemptResult) -> int | None:
    """The model compares the two best attempts in both orders (position bias); a winner only when both agree."""
    votes: list[int] = []
    reasons: list[str] = []
    services: ModelAccess = context.services
    for a, b in ((first, second), (second, first)):
        prompt = PAIRWISE_PROMPT.format(task=record.task[:3000], facts_a=_facts(a), facts_b=_facts(b),
                                        diff_a=a.diff[:MAX_JUDGE_DIFF_CHARS // 2], diff_b=b.diff[:MAX_JUDGE_DIFF_CHARS // 2])
        try:
            reply = await services.ollama.chat(context.model_name, [{"role": "user", "content": prompt}],
                                               think=False, options={"temperature": 0.0, "seed": 13})
        except Exception as exc:
            logger.warning("Pairwise judge not available: %s", exc)
            return None
        text = reply.get("content", "") if isinstance(reply, dict) else str(reply)
        found = re.search(r"WINNER:\s*\**\s*([AB])\b", text, re.IGNORECASE)
        reason = re.search(r"REASON:\s*(.+)", text, re.IGNORECASE)
        if not found:
            return None
        votes.append(a.number if found.group(1).upper() == "A" else b.number)
        reasons.append((reason.group(1) if reason else "").strip()[:300])
    winner = votes[0] if len(set(votes)) == 1 else None
    record.pairwise = {"a": first.number, "b": second.number, "winner": winner,
                       "reason": reasons[0] if winner is not None else " / ".join(r for r in reasons if r)[:400]}
    return winner


def pick_reason(attempt: AttemptResult) -> str:
    parts = [_facts(attempt)]
    if attempt.judge_rating is not None:
        parts.append(f"judge {attempt.judge_rating}/10")
    if attempt.critic_rating is not None:
        parts.append(f"critic {attempt.critic_rating}/10")
    if attempt.pairwise_won:
        parts.append("preferred by the pairwise judge")
    return f"score {attempt.score}: " + ", ".join(parts)
