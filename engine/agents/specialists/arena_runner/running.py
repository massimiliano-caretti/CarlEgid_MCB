"""run_arena: the attempts run, verified and the best one picked; their summary."""

from __future__ import annotations

import asyncio
import contextlib
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.agents.runs import agent_runs
from engine.agents.runs.phase_ledger import note_selection
from engine.coding.strategies.arena import (
    STATUS_FAILED, STATUS_READY, ArenaRecord, AttemptResult, arena_store, score_attempt, tests_words,
)
from engine.coding.workspace.worktrees import FileChange
from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext
from engine.core.service_views import ModelAccess, PermissionsSandbox, TurnServices

if TYPE_CHECKING:
    pass

from engine.agents.specialists.arena_runner.common import (
    APPROACH_HINTS,
    ATTEMPT_TEMPERATURES,
    DEFAULT_ATTEMPTS,
    ISOLATED_EXCLUDED_TOOLS,
    MAX_ATTEMPTS,
    MIN_ATTEMPTS,
    PAIRWISE_MARGIN,
    logger,
)
from engine.agents.specialists.arena_runner.worktrees import (
    IsolatedServices,
    _work_context,
    drop_bytecode,
    isolated_task,
    rebase_changes,
    worktree_manager,
    write_changes,
)
from engine.agents.specialists.arena_runner.scoring import (
    critic_model,
    critic_rate,
    cross_validate,
    judge_attempt,
    pairwise_judge,
    pick_reason,
    score_worktree,
)
from engine.agents.specialists.arena_runner import scoring as _scoring_module   # patched names: read at call time


def clamp_attempts(value: Any) -> int:
    try:
        count = int(value or DEFAULT_ATTEMPTS)
    except (TypeError, ValueError):
        count = DEFAULT_ATTEMPTS
    return min(max(count, MIN_ATTEMPTS), MAX_ATTEMPTS)


async def run_attempt(context: ToolContext, record: ArenaRecord, attempt: AttemptResult, *, test_command: str = "",
                      test_target: str = "", options: dict | None = None, judge: bool = True,
                      with_baseline: bool = False, base_changes: list[FileChange] | None = None,
                      run_agent: bool = True, start_changes: list[FileChange] | None = None,
                      max_steps: int | None = None, task_text: str | None = None,
                      timeout_s: float | None = None) -> None:
    """
    Creates the worktree, runs the agent with its budget, scores the result, removes the worktree.
    base_changes (best-of-N): the turn's changes, already in the project; the copy is reset to the state before the
    turn first (so the attempt starts where the turn started) and the changes are recorded relative to it.
    run_agent False (best-of-N attempt 1): no agent, the copy as it is (with the turn's changes) is only scored.
    start_changes (tree search): changes relative to the state before the turn written into the copy after the reset,
    so the agent continues a partial attempt; max_steps / task_text / timeout_s override the arena's budget and task.
    """
    from engine.agents.specialists.specialist_runner import IsolatedRun, run_specialist

    services: TurnServices = context.services
    settings = services.settings.agent
    manager = worktree_manager(services)
    isolated_services = IsolatedServices(services)
    started = time.monotonic()
    attempt.status = "running"
    arena_store(services).save(record)
    label = f"{record.agent} #{attempt.number}" if record.kind != "delegate" else f"{record.agent} (isolated)"
    # Listed among the running sub-agents of the turn from the copy to the score (the agent inside reuses the
    # entry); scoring the changes of the turn itself (run_agent False) is not an agent
    listed = contextlib.ExitStack()
    run_id = listed.enter_context(agent_runs.track(
        label, "isolated" if record.kind == "delegate" else record.kind, task_text or record.task,
        agent_runs.STARTING)) if run_agent else None
    try:
        worktree = await manager.create(Path(record.project_root), record.id, attempt.number, context=context)
    except BaseException:
        listed.close()
        raise
    work_context = _work_context(context, isolated_services, worktree.path)
    try:
        if base_changes and run_agent:
            await asyncio.to_thread(write_changes, worktree.path, base_changes, before=True)
        if start_changes and run_agent:
            await asyncio.to_thread(write_changes, worktree.path, start_changes)
        if with_baseline:
            await context.status(msg("Arena: running the tests of the current project"))
            record.baseline_tests = await _scoring_module.run_worktree_tests(work_context, worktree.path, test_command, test_target)
        if run_agent:
            isolation = IsolatedRun(
                project_root=worktree.path, services=isolated_services, label=label,
                excluded_tools=ISOLATED_EXCLUDED_TOOLS, options=dict(options or {}),
                max_steps=max_steps or int(getattr(settings, "arena_max_steps", 0) or 0) or None,
            )
            timeout = float(timeout_s or getattr(settings, "arena_attempt_timeout_s", 0) or 900)
            gpu = getattr(services.ollama, "gpu", None)
            if gpu is not None and gpu.generation_busy:
                await context.status(msg("Queued for the GPU: {count} generations before this one", count=gpu.queued_generations))
            try:
                report, _ = await asyncio.wait_for(
                    run_specialist(record.agent, isolated_task(task_text or record.task, worktree, attempt.hint), context,
                                   isolation),
                    timeout=timeout)
                attempt.report, attempt.status = (report or "")[:4000], "done"
            except asyncio.TimeoutError:
                attempt.status, attempt.error = "timeout", f"time budget of {timeout:.0f} s exhausted"
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Arena attempt %s failed", attempt.number)
                attempt.status, attempt.error = "failed", f"{type(exc).__name__}: {exc}"[:500]
            changes, skipped = await asyncio.to_thread(manager.collect_changes, worktree)
            if base_changes:
                changes = rebase_changes(changes, base_changes)
            attempt.set_changes(changes, skipped)
        else:
            attempt.status = "done"
            attempt.set_changes(list(base_changes or []), [])
        if attempt.changes:
            agent_runs.update(run_id, agent_runs.SCORING)
            await context.status(msg("Arena: scoring attempt {number}", number=attempt.number))
            await asyncio.to_thread(drop_bytecode, worktree.path, [c["path"] for c in attempt.changes])
            await score_worktree(context, work_context, worktree, record, attempt, test_command, test_target)
    finally:
        if run_agent:
            attempt.duration_s = round(time.monotonic() - started, 1)
        try:
            await manager.remove(worktree)
        finally:
            listed.close()
    if judge and attempt.changes:
        await judge_attempt(context, record.task, attempt)


async def verify_and_pick(context: ToolContext, record: ArenaRecord, *, base_changes: list[FileChange] | None = None,
                          cross_tests: bool = True, pairwise: bool = True) -> int | None:
    """
    Hybrid verifier over the scored attempts: cross tests, critic model, scores, pairwise judge of the two best.
    Eligibility first (arena.eligibility_problem): only an attempt passing the mandatory criteria is picked, the
    pairwise judge compares only two eligible attempts. Sets record.auto_pick / pick_reason / validated (auto_pick None
    when no attempt changed anything or none is eligible: validated False, pick_reason says why) and returns the pick.
    """
    services: ModelAccess = context.services
    usable = [a for a in record.attempts if a.changes]
    if not usable:
        record.auto_pick, record.pick_reason, record.validated = None, "", None
        return None
    if cross_tests and len(usable) > 1:
        try:
            await cross_validate(context, record, base_changes)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Cross tests skipped: %s", exc)
    critic = await critic_model(services)
    if critic:
        await context.status(msg("Arena: the critic model rates the attempts"))
        for attempt in usable:
            await critic_rate(context, critic, record.task, attempt)
    tests_available = record.tests_available()
    for attempt in record.attempts:
        attempt.pairwise_won = False
        attempt.score = score_attempt(attempt, tests_available)

    def rank_key(attempt: AttemptResult) -> tuple:
        return record.rank_key(attempt, tests_available)

    ranked = sorted(usable, key=rank_key)
    if (pairwise and len(ranked) > 1 and ranked[0].score - ranked[1].score <= PAIRWISE_MARGIN
            and not rank_key(ranked[0])[0] and not rank_key(ranked[1])[0]):      # two eligible attempts
        await context.status(msg("Arena: comparing the two best attempts"))
        winner = await pairwise_judge(context, record, ranked[0], ranked[1])
        if winner is None:
            # Opt-in external expert (agent.expert_calls, off by default): the user's own endpoint decides the tie
            from engine.agents.strategy.expert_call import pick_between
            winner = await pick_between(context, record, ranked[0], ranked[1])
        if winner is not None:
            chosen = record.attempt(winner)
            chosen.pairwise_won = True
            chosen.score = score_attempt(chosen, tests_available)
            ranked = sorted(usable, key=rank_key)
    if rank_key(ranked[0])[0]:                     # no eligible attempt: partial, never picked as validated
        record.auto_pick, record.validated = None, False
        record.pick_reason = "no attempt passed the mandatory checks: " + "; ".join(
            f"attempt {a.number}: {record.not_eligible(a, tests_available)}" for a in ranked)[:600]
        return None
    record.auto_pick, record.validated = ranked[0].number, True
    record.pick_reason = pick_reason(ranked[0])
    note_selection(record.kind, record.attempts, record.auto_pick)   # selector accuracy (engine/agents/runs/phase_ledger.py)
    return record.auto_pick


# --------------------------------------------------------------------------- #
# Arena and isolated delegation
# --------------------------------------------------------------------------- #

async def run_arena(context: ToolContext, task: str, attempts: int = DEFAULT_ATTEMPTS, test_command: str = "",
                    test_target: str = "", agent: str = "coder") -> ArenaRecord:
    """Runs the attempts one after another and returns the scored record (status ready or failed)."""
    if context.project_root is None:
        raise ValueError("no project open")
    services: PermissionsSandbox = context.services
    store = arena_store(services)
    record = store.create(context.conversation_id, context.project_root, task, kind="arena", agent=agent)
    worktree_manager(services).activate(record.id)
    count = clamp_attempts(attempts)
    record.attempts = [AttemptResult(n, hint=APPROACH_HINTS[(n - 1) % len(APPROACH_HINTS)]) for n in range(1, count + 1)]
    store.save(record)
    try:
        for attempt in record.attempts:
            await context.status(msg("Arena: attempt {number} of {count}", number=attempt.number, count=count))
            options = {"temperature": ATTEMPT_TEMPERATURES[(attempt.number - 1) % len(ATTEMPT_TEMPERATURES)],
                       "seed": 4000 + attempt.number}
            try:
                await run_attempt(context, record, attempt, test_command=test_command, test_target=test_target,
                                  options=options, with_baseline=attempt.number == 1)
            except asyncio.CancelledError:
                raise
            except Exception as exc:            # e.g. the worktree could not be created
                logger.exception("Arena attempt %s not run", attempt.number)
                attempt.status, attempt.error = "failed", f"{type(exc).__name__}: {exc}"[:500]
            store.save(record)
        tests_available = record.baseline_tests is not None or any(a.tests_ran for a in record.attempts)
        for attempt in record.attempts:
            attempt.score = score_attempt(attempt, tests_available)
        await verify_and_pick(context, record, cross_tests=bool(getattr(services.settings.agent, "arena_cross_tests", True)))
        record.status = STATUS_READY if any(a.changes for a in record.attempts) else STATUS_FAILED
        if record.status == STATUS_FAILED:
            record.message = "no attempt changed any file"
        store.save(record)
        return record
    except asyncio.CancelledError:
        record.status, record.message = STATUS_FAILED, "interrupted"
        store.save(record)
        raise
    finally:
        await worktree_manager(services).remove_group(record.id)


async def run_isolated_delegation(context: ToolContext, agent: str, task: str) -> ArenaRecord:
    """One specialist in a worktree: its changes come back as a diff to apply or discard (no judge)."""
    if context.project_root is None:
        raise ValueError("no project open")
    services: PermissionsSandbox = context.services
    store = arena_store(services)
    record = store.create(context.conversation_id, context.project_root, task, kind="delegate", agent=agent)
    worktree_manager(services).activate(record.id)
    attempt = AttemptResult(1)
    record.attempts = [attempt]
    store.save(record)
    try:
        await run_attempt(context, record, attempt, judge=False)
        attempt.score = score_attempt(attempt, attempt.tests_ran)
        record.status = STATUS_READY if attempt.changes else STATUS_FAILED
        if not attempt.changes:
            record.message = "no file changed"
        store.save(record)
        return record
    except BaseException:
        record.status, record.message = STATUS_FAILED, "interrupted"
        store.save(record)
        raise
    finally:
        await worktree_manager(services).remove_group(record.id)


# --------------------------------------------------------------------------- #
# Text for the model
# --------------------------------------------------------------------------- #

def describe_attempt(attempt: AttemptResult, diff_chars: int, not_eligible: str = "") -> str:
    tests = tests_words(attempt)
    files = ", ".join(f"{f['path']} ({f['status']})" for f in attempt.files) or "no file changed"
    if attempt.repro_ran:
        tests += f", reproduction test {'PASSES' if attempt.repro_passed else 'FAILS'}"
    if attempt.cross_ran:
        tests += f", other attempts' tests {attempt.cross_passed}/{attempt.cross_passed + attempt.cross_failed}"
    lines = [f"### Attempt {attempt.number}: score {attempt.score} ({attempt.status}) - {tests}, "
             f"lint errors {attempt.lint_errors}, {attempt.diff_lines} diff lines",
             f"Files: {files}"]
    if not_eligible and attempt.changes:
        lines.append(f"NOT ELIGIBLE (partial, not verified): {not_eligible}")
    if attempt.changes and attempt.serious_lint is None:
        from engine.coding.analysis.serious_lint import NOT_COMPARED
        lines.append(f"Note: {NOT_COMPARED}, no exclusion by lint.")
    if attempt.judge_summary:
        lines.append(f"Judge ({attempt.judge_rating}/10): {attempt.judge_summary}")
    if attempt.critic_rating is not None:
        lines.append(f"Critic model: {attempt.critic_rating}/10")
    if attempt.error:
        lines.append(f"Problem: {attempt.error}")
    if attempt.diff and diff_chars > 0:
        diff = attempt.diff if len(attempt.diff) <= diff_chars else attempt.diff[:diff_chars] + "\n... (diff truncated)"
        lines.append(f"```diff\n{diff}\n```")
    return "\n".join(lines)


def arena_summary(record: ArenaRecord, max_chars: int) -> str:
    """Ranked list for the model: the best attempt with more of its diff, the others shorter."""
    baseline = record.baseline_tests
    header = [f"Arena {record.id}: {len(record.attempts)} attempts on the task, ranked by score (0-100)."]
    if baseline:
        header.append(f"Tests before the attempts: {baseline['passed']} passed, {baseline['failed']} failed, "
                      f"{baseline['errors']} errors.")
    if record.auto_pick:
        header.append(f"Automatic pick: attempt {record.auto_pick} ({record.pick_reason}).")
    elif record.validated is False:
        header.append("NO ATTEMPT IS VALIDATED: none passed the mandatory checks (no failing test introduced, the "
                      "reproduction test, a run without errors, the tests run). Any attempt is at most a partial, "
                      "unverified fix: say so to the user.")
    if record.pairwise and record.pairwise.get("reason"):
        header.append(f"Pairwise judge (attempts {record.pairwise['a']} vs {record.pairwise['b']}): "
                      f"{record.pairwise['reason']}")
    ranking = record.ranking()
    budget = max(1500, max_chars - 1500)
    available = record.tests_available()
    parts = [describe_attempt(attempt, budget // 2 if index == 0 else budget // (2 * max(1, len(ranking) - 1)),
                              record.not_eligible(attempt, available))
             for index, attempt in enumerate(ranking)]
    footer = ("NOTHING HAS BEEN APPLIED to the project yet. The user can apply one attempt from the Arena card in the "
              "chat; if the user asks you to, call arena with action='apply', arena_id and attempt. Tell the user which "
              "attempt you recommend and why.") if record.status == STATUS_READY else (
              f"No usable attempt ({record.message or 'no change'}).")
    return "\n".join(header) + "\n\n" + "\n\n".join(parts) + "\n\n" + footer
