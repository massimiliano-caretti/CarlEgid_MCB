"""
Automatic best-of-N for coding turns: CarlEgid tries the task again in isolated copies and picks the winner itself.

When (agent.best_of_n: auto | on | off; default auto):
  auto  only at effort deep / heavy (a failed, stuck or error turn below deep effort does NOT start it: the extra
        attempts would reuse the same model for up to best_of_n_max_s after a turn that already failed)
  on    every coding turn that changed files (except fast effort and plan mode)
Never for network users, without computer access, without a restore point of the turn, or when N would be 1.

How:
  1. attempt 1 is the turn itself: its changes (already in the project) are read from the turn's restore point
     (engine/coding/workspace/checkpoints.py) and scored in a copy like any other attempt
  2. attempts 2..N run one after another (one GPU) in worktrees reset to the state BEFORE the turn, each with a
     different approach hint and sampling (agents/arena_runner.py run_attempt with base_changes)
  3. the hybrid verifier picks the winner (arena_runner.verify_and_pick): tests of the project, the reproduction test,
     the tests written by the other attempts, lint, diff size, the judge, the optional critic model, the pairwise
     judge of the two best
  4. if the pick is not attempt 1, switching the project to it goes through the permission system exactly like
     "apply" on the Arena card (always asks unless the chat has "Approve all"); denied = the turn's changes stay
  5. a short message with the Arena card closes the turn: the user can still switch to any other attempt

Adaptive N (adaptive_attempts): from the effort and the difficulty estimate (engine/agents/strategy/difficulty.py), capped by
the hardware: the measured duration of the turn is the cost of one attempt and agent.best_of_n_max_s the budget of
the extra attempts; without a GPU at most 2 attempts.
Then the adaptive strategy budget (engine/agents/strategy/strategy_budget/) may reduce or skip them: cost estimated from
the speed measured for the model on this machine against the time left in the turn (never more attempts).

Per turn (the request's best_of_n, the coding bench's --best-of-n): 0 = off, 2-4 = exactly that many attempts on a
coding turn that changed files (the trigger's other rules hold), with no adaptive N and no estimate.

Budget (agent.best_of_n_budget, the request's best_of_n_budget; F113b):
  full   (default) each extra attempt has the Arena's own budget (arena_max_steps, arena_attempt_timeout_s): N
         attempts cost about N single attempts (as before)
  split  the N attempts share ONE attempt's budget, decided at the start of the turn (split_plan): the turn's steps
         (agent.coding_max_steps after the effort) and its time (the request's time_budget_s, else
         arena_attempt_timeout_s) divided by N (strategy_budget.split_budget). The turn itself is attempt 1: it runs with
         steps/N and stops at the next step boundary after time/N (chat_budget.must_close); the extra attempts get
         steps/N and at most time/N each from what the turn left of the whole time (fewer attempts when less than
         MIN_ATTEMPT_S each is left). The scoring of the attempts is not part of the attempts' budget.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.coding.strategies.arena import (
    BEST_OF_N, STATUS_APPLIED, STATUS_FAILED, ArenaError, ArenaRecord, AttemptResult, arena_card, arena_store,
)
from engine.coding.workspace.worktrees import FileChange, text_hash
from engine.core import stream_events
from engine.core.i18n import msg
from engine.core.ids import new_id
from engine.core.service_views import ChatWorkspace, ConversationStorage, PermissionsSandbox, SettingsView

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

MODE_AUTO, MODE_ON, MODE_OFF = "auto", "on", "off"
BUDGET_FULL, BUDGET_SPLIT = "full", "split"
DEFAULT_MAX_S = 1800.0
MIN_EXTRA_S = 60.0                     # under a caller's time budget: less than this is not one attempt and its scoring
MIN_ATTEMPT_S = 30.0                   # an attempt never costs less than this in the time estimate
TURN_HINT = "the turn's own changes"


# --------------------------------------------------------------------------- #
# When and how many
# --------------------------------------------------------------------------- #

def mode_of(settings: Any) -> str:
    value = str(getattr(settings, "best_of_n", MODE_AUTO) or MODE_AUTO).strip().lower()
    return value if value in (MODE_AUTO, MODE_ON, MODE_OFF) else MODE_AUTO


def budget_mode_of(settings: Any, override: str | None = None) -> str:
    """full | split: the request's best_of_n_budget, else agent.best_of_n_budget (anything else = full)."""
    for value in (override, getattr(settings, "best_of_n_budget", BUDGET_FULL)):
        text = str(value or "").strip().lower()
        if text in (BUDGET_FULL, BUDGET_SPLIT):
            return text
    return BUDGET_FULL


def requested_attempts(override: Any) -> int | None:
    """The request's best_of_n: None = the setting decides, 0 = off, 2-4 = exactly that many attempts."""
    if override is None or isinstance(override, bool):
        return None
    try:
        count = int(override)
    except (TypeError, ValueError):
        return None
    return 0 if count < 2 else min(count, 4)


def _wanted(mode: str, effort: str, override: int | None) -> str:
    """Why best-of-N is wanted by the setting or the request before the turn's own facts ("" = it is not)."""
    if override is not None:
        return "request" if override >= 2 and effort != "fast" else ""
    if mode == MODE_OFF or effort == "fast":
        return ""
    if mode == MODE_ON:
        return "on"
    return "effort" if effort in ("deep", "heavy") else ""


def trigger(settings: Any, loop, context: "ToolContext", effort: str, override: int | None = None) -> str:
    """
    Why best-of-N runs for this turn ("" = it does not): "request" (the request's best_of_n), "on" (the setting) or
    "effort" (deep / heavy). A failed, stuck or error turn below deep effort does not start it: the extra attempts
    would reuse the same model for up to best_of_n_max_s after a turn that already failed.
    """
    why = _wanted(mode_of(settings), effort, requested_attempts(override))
    if not why:
        return ""
    if not getattr(loop, "modified_files", None) or context.project_root is None:
        return ""
    if context.restricted or not context.computer_access or getattr(context, "plan_mode", False) or context.agent_label:
        return ""
    return why


def adaptive_attempts(effort: str, difficulty_score: int | None, failed: bool, gpu_available: bool,
                      attempt_s: float, budget_s: float, max_attempts: int = 4) -> int:
    """
    Number of attempts (the turn's own included): 2 by default, 3 at heavy effort, one more for a very hard task
    (difficulty score) or a failed heavy turn; at most 2 without a GPU; the extra attempts must fit budget_s with
    the measured cost of one attempt. 1 = do not run.
    """
    count = planned_attempts(effort, difficulty_score, failed, gpu_available, max_attempts)
    per_attempt = max(MIN_ATTEMPT_S, float(attempt_s or 0))
    fitting = 1 + int(max(0.0, float(budget_s or 0)) // per_attempt)
    return max(1, min(count, fitting, max_attempts))


def planned_attempts(effort: str, difficulty_score: int | None, failed: bool = False, gpu_available: bool = True,
                     max_attempts: int = 4) -> int:
    """adaptive_attempts before the time fit: 2, 3 at heavy effort, +1 very hard task, +1 failed heavy turn."""
    from engine.agents.strategy.difficulty import DEEP_SCORE

    count = 3 if effort == "heavy" else 2
    if difficulty_score is not None and difficulty_score >= DEEP_SCORE + 2:
        count += 1
    if failed and effort == "heavy":
        count += 1
    if not gpu_available:
        count = min(count, 2)
    return max(1, min(count, max_attempts))


class ModeView:
    """The agent settings with best_of_n replaced for one turn (the strategy selector's pick)."""

    def __init__(self, base: Any, mode: str):
        self._base, self.best_of_n = base, mode

    def __getattr__(self, name: str) -> Any:
        return getattr(self._base, name)


@dataclass(frozen=True)
class SplitPlan:
    """best_of_n_budget split: the N attempts of the turn share one attempt's steps and seconds."""
    attempts: int                   # N, the turn's own attempt included
    steps: int                      # steps of each attempt (the turn's own included)
    seconds: float                  # seconds of each attempt
    total_s: float                  # the single attempt's whole time, shared by the N attempts
    reason: str = ""                # why best-of-N is wanted ("request" / "on" / "effort")

    def extras(self, turn_seconds: float) -> tuple[int, float]:
        """
        (attempts, seconds of each extra attempt) after a turn that took turn_seconds: the extras share what the turn
        left of total_s, at most `seconds` each; fewer attempts when less than MIN_ATTEMPT_S each is left (1 = none).
        """
        left = max(0.0, self.total_s - max(0.0, float(turn_seconds or 0)))
        extra = self.attempts - 1
        while extra > 0:
            each = min(self.seconds, left / extra)
            if each >= MIN_ATTEMPT_S:
                return 1 + extra, each
            extra -= 1
        return 1, 0.0


def split_plan(settings: Any, *, effort: str, coding: bool, eligible: bool, max_steps: int,
               time_budget_s: float | None, difficulty_score: int | None = None, attempts: Any = None,
               budget: str | None = None, tree_search: bool = False) -> SplitPlan | None:
    """
    The split budget of a turn, decided before its loop (None = the turn runs as before: budget full, best-of-N not
    wanted, not a coding turn, not eligible (fast / lean / plan / restricted / no project), tree search on instead, or
    fewer than 2 attempts fit the steps). attempts / budget: the request's best_of_n / best_of_n_budget.
    """
    from engine.agents.strategy.strategy_budget import split_budget

    if budget_mode_of(settings, budget) != BUDGET_SPLIT or not coding or not eligible or tree_search:
        return None
    requested = requested_attempts(attempts)
    why = _wanted(mode_of(settings), effort, requested)
    if not why:
        return None
    count = requested if requested is not None else planned_attempts(effort, difficulty_score)
    timeout = float(getattr(settings, "arena_attempt_timeout_s", 0) or 900)
    total = float(time_budget_s) if time_budget_s and time_budget_s > 0 else timeout
    count, steps, seconds = split_budget(max_steps, total, count)
    if count < 2:
        return None
    return SplitPlan(count, steps, seconds, total, why)


async def gpu_available(services: SettingsView) -> bool:
    """An NVIDIA GPU is detected (nvidia-smi); False without one (CPU or another vendor: fewer attempts)."""
    try:
        from engine.llm.residency.gpu_memory import query_gpu_memory
        memory = await query_gpu_memory()
        return bool(memory.available)
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# The turn's own attempt
# --------------------------------------------------------------------------- #

def turn_changes(services: PermissionsSandbox, context: "ToolContext") -> list[FileChange] | None:
    """
    The turn's changes relative to the project root, from its restore point (original bytes) and the files now.
    None when they cannot be represented exactly (no restore point, a file outside the project, not UTF-8 text).
    """
    store = getattr(services, "checkpoints", None)
    if store is None or context.project_root is None:
        return None
    root = Path(context.project_root).resolve()
    changes: list[FileChange] = []
    for path, _ in store.turn_changes(context.conversation_id):
        path = Path(path).resolve()
        if not path.is_relative_to(root):
            return None
        known, original = store.turn_original(context.conversation_id, path)
        if not known:
            return None
        try:
            before = original.decode("utf-8") if original is not None else None
            after = path.read_bytes().decode("utf-8") if path.is_file() else None
        except (OSError, UnicodeDecodeError):
            return None
        if before != after:
            changes.append(FileChange(path.relative_to(root).as_posix(), before, after, text_hash(before)))
    return changes


# --------------------------------------------------------------------------- #
# Run
# --------------------------------------------------------------------------- #

async def run_best_of_n(context: "ToolContext", task: str, attempts: int, base: list[FileChange], *,
                        turn_report: str = "", turn_seconds: float = 0.0, max_steps: int | None = None,
                        timeout_s: float | None = None) -> ArenaRecord:
    """
    Attempt 1 = the turn (scored), attempts 2..N in copies reset to the state before the turn, hybrid pick. max_steps /
    timeout_s: each extra attempt's budget (the split plan's); None = the Arena's (arena_max_steps, arena_attempt_timeout_s).
    """
    from engine.agents.specialists.arena_runner import (
        APPROACH_HINTS, ATTEMPT_TEMPERATURES, run_attempt, verify_and_pick, worktree_manager,
    )

    services: PermissionsSandbox = context.services
    store = arena_store(services)
    record = store.create(context.conversation_id, context.project_root, task, kind=BEST_OF_N, agent="coder")
    manager = worktree_manager(services)
    manager.activate(record.id)
    record.attempts = [AttemptResult(1, hint=TURN_HINT)] + [
        AttemptResult(n, hint=APPROACH_HINTS[(n - 1) % len(APPROACH_HINTS)]) for n in range(2, attempts + 1)]
    store.save(record)
    try:
        first = record.attempts[0]
        first.report, first.duration_s = turn_report[:4000], round(turn_seconds, 1)
        await context.status(msg("Best of {count}: scoring the changes of this turn", count=attempts))
        await run_attempt(context, record, first, base_changes=base, run_agent=False)
        for attempt in record.attempts[1:]:
            await context.status(msg("Best of {count}: attempt {number} in an isolated copy", count=attempts,
                                     number=attempt.number))
            options = {"temperature": ATTEMPT_TEMPERATURES[(attempt.number - 1) % len(ATTEMPT_TEMPERATURES)],
                       "seed": 5000 + attempt.number}
            try:
                await run_attempt(context, record, attempt, options=options, base_changes=base,
                                  with_baseline=attempt.number == 2, max_steps=max_steps, timeout_s=timeout_s)
            except asyncio.CancelledError:
                raise
            except Exception as exc:              # e.g. the worktree could not be created: the others remain
                logger.exception("Best-of-N attempt %s not run", attempt.number)
                attempt.status, attempt.error = "failed", f"{type(exc).__name__}: {exc}"[:500]
            store.save(record)
        await verify_and_pick(context, record, base_changes=base,
                              cross_tests=bool(getattr(services.settings.agent, "arena_cross_tests", True)))
        record.status, record.applied_attempt = STATUS_APPLIED, 1        # the turn's changes are in the project
        store.save(record)
        return record
    except asyncio.CancelledError:
        record.status, record.message = STATUS_FAILED, "interrupted"
        store.save(record)
        raise
    finally:
        await manager.remove_group(record.id)


def _reason_text(attempt: AttemptResult) -> str:
    parts = [str(msg("score {score}", score=attempt.score))]
    if attempt.tests_ran and attempt.tests_uncounted:
        parts.append(str(msg("test command succeeded (number of tests unknown)")))
    elif attempt.tests_ran:
        total = attempt.tests_passed + attempt.tests_failed + attempt.tests_errors
        parts.append(str(msg("tests {passed}/{total}", passed=attempt.tests_passed, total=total)))
    if attempt.repro_ran:
        parts.append(str(msg("reproduction test passes") if attempt.repro_passed else msg("reproduction test fails")))
    if attempt.cross_ran:
        parts.append(str(msg("other attempts' tests {passed}/{total}", passed=attempt.cross_passed,
                             total=attempt.cross_passed + attempt.cross_failed)))
    if attempt.pairwise_won:
        parts.append(str(msg("preferred by the pairwise judge")))
    return ", ".join(parts)


async def switch_with_permission(services: PermissionsSandbox, loop, context: "ToolContext", record: ArenaRecord, pick: int,
                                 summary: str, emit) -> bool | None:
    """
    Switches the project from the turn's changes (attempt 1) to attempt `pick` through the permission system, exactly
    like "apply" on the Arena card (always asks unless the chat has "Approve all"). True when switched, False when
    refused or not applicable, None when the request or the switch failed (the project may be partially switched).
    Never raises.
    """
    arguments = {"action": "apply", "arena_id": record.id, "attempt": pick}
    try:
        allowed = await services.permissions.request(context.conversation_id, "arena", arguments, summary, emit,
                                                     force_ask=True)
        if not allowed:
            return False
        try:
            switched = arena_store(services).switch(services, record, pick)
        except ArenaError as exc:
            logger.info("Pick %s of %s not applied: %s", pick, record.kind, exc)
            return False
        root = Path(context.project_root).resolve()
        for relative in switched:
            path = root / relative
            if path not in loop.modified_files:
                loop.modified_files.append(path)
        return True
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Switch to pick %s of %s failed: %s", pick, record.kind, exc, exc_info=True)
        return None


async def _announce(services: ConversationStorage, context: "ToolContext", transcript, model_name: str, text: str, record: ArenaRecord,
                    emit) -> None:
    """A short system-written answer with the Arena card (saved in the chat like any answer)."""
    message_id = new_id()
    await emit(stream_events.message_start(message_id, model_name))
    await emit(stream_events.token(text))
    saved = transcript.add_assistant(text, "", [], model_name, message_id) if transcript is not None else None
    if saved is not None:
        await emit(stream_events.message_end(saved))
    from engine.agents.review.coordinator import attach_card
    await attach_card(services, context.conversation_id, arena_card(record), emit)


async def maybe_best_of_n(services: ChatWorkspace, loop, context: "ToolContext", *, task: str, final_text: str, effort: str,
                          model_name: str, emit, transcript=None, difficulty_score: int | None = None,
                          turn_seconds: float = 0.0, attempts: Any = None, mode: str | None = None) -> ArenaRecord | None:
    """
    End of a coding turn: runs best-of-N when trigger() says so and N >= 2, then switches the project to the pick
    (with permission) and announces it. Never raises (a failure leaves the turn's changes as they are). attempts: the
    request's best_of_n (exactly N); loop.best_of_n_plan: the split budget decided at the start of the turn; mode: the
    strategy selector's pick for this turn in place of agent.best_of_n (None = the setting).
    """
    settings = services.settings.agent if mode is None else ModeView(services.settings.agent, mode)
    try:
        why = trigger(settings, loop, context, effort, attempts)
        if not why:
            return None
        base = turn_changes(services, context)
        if not base:
            return None
        plan = getattr(loop, "best_of_n_plan", None)
        if isinstance(plan, SplitPlan):
            count, each_s = plan.extras(turn_seconds)
            loop._trace.event("best_of_n", f"split budget: {count} of {plan.attempts} attempts, {plan.steps} steps and "
                                           f"{each_s:.0f} s each extra ({why})", problem=False)
            if count < 2:
                logger.info("Best-of-N (split) skipped: the turn left %.0f s of %.0f s", plan.total_s - turn_seconds,
                            plan.total_s)
                return None
            record = await run_best_of_n(context, task, count, base, turn_report=final_text, turn_seconds=turn_seconds,
                                         max_steps=plan.steps, timeout_s=each_s)
        else:
            record = await _run_full(services, settings, loop, context, task=task, final_text=final_text,
                                     effort=effort, difficulty_score=difficulty_score, turn_seconds=turn_seconds,
                                     why=why, base=base, attempts=requested_attempts(attempts))
        if record is None:
            return None
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Best-of-N not completed: %s", exc, exc_info=True)
        return None
    return await _conclude(services, loop, context, record, model_name, emit, transcript)


async def _run_full(services: SettingsView, settings, loop, context: "ToolContext", *, task: str, final_text: str, effort: str,
                    difficulty_score: int | None, turn_seconds: float, why: str, base: list[FileChange],
                    attempts: int | None) -> ArenaRecord | None:
    """Budget full: the request's exact N, else the adaptive N and the strategy budget's estimate (as before)."""
    if attempts is not None and attempts >= 2:
        loop._trace.event("best_of_n", f"{attempts} attempts ({why})", problem=False)
        return await run_best_of_n(context, task, attempts, base, turn_report=final_text, turn_seconds=turn_seconds)
    budget = float(getattr(settings, "best_of_n_max_s", DEFAULT_MAX_S) or DEFAULT_MAX_S)
    timeout = float(getattr(settings, "arena_attempt_timeout_s", 0) or 900)
    count = adaptive_attempts(effort, difficulty_score, False, await gpu_available(services),
                              min(turn_seconds, timeout) if turn_seconds else timeout, budget)
    from engine.agents.strategy import turn_deadline
    room = turn_deadline.limit(loop, budget, least=MIN_EXTRA_S)              # the caller's time budget of the turn
    if count < 2 or room.too_short:
        logger.info("Best-of-N skipped: no extra attempt fits %.0f s", room.seconds)
        return None
    from engine.agents.strategy.strategy_budget import gate
    estimator = gate(loop)                  # measured speed vs time left (inert without measurements)
    if estimator is not None:
        count = estimator.best_of_n(count, attempt_s=turn_seconds, turn_steps=int(getattr(loop, "steps", 0) or 0),
                                    why=why, mode=mode_of(settings))
        if count < 2:
            return None
    loop._trace.event("best_of_n", f"{count} attempts ({why})", problem=False)
    each = {"timeout_s": min(timeout, room.seconds / (count - 1))} if room.clamped else {}
    return await run_best_of_n(context, task, count, base, turn_report=final_text, turn_seconds=turn_seconds, **each)


async def _conclude(services: ChatWorkspace, loop, context: "ToolContext", record: ArenaRecord, model_name: str, emit,
                    transcript) -> ArenaRecord:
    """The pick: switched to with permission when it is not the turn's own attempt, then announced with its card."""
    pick = record.auto_pick
    picked = record.attempt(pick) if pick else None
    if picked is None and record.validated is False:
        text = str(msg("Best of {count}: no attempt passed the mandatory checks ({reason}). The changes above stay "
                       "but are NOT verified: treat them as a partial fix. The Arena card lists the attempts.",
                       count=len(record.attempts), reason=record.not_eligible(record.attempts[0])))
    elif picked is None:
        text = str(msg("Best of {count}: no other attempt produced a usable change; the changes above stay.",
                       count=len(record.attempts)))
    elif pick == 1:
        text = str(msg("Best of {count}: I compared {count} complete attempts at this task and the changes above are "
                       "the best ({reason}). The Arena card lets you apply another attempt instead.",
                       count=len(record.attempts), reason=_reason_text(picked)))
    else:
        summary = msg("Best of {count}: replace the changes of this turn with attempt {number} ({reason}); a restore "
                      "point is created.", count=len(record.attempts), number=pick, reason=_reason_text(picked))
        allowed = await switch_with_permission(services, loop, context, record, pick, str(summary), emit)
        if allowed is None:
            text = str(msg("Best of {count}: switching to attempt {number} failed and the project may be partially "
                           "switched: use \"Undo changes\" to go back. The Arena card lists the attempts.",
                           count=len(record.attempts), number=pick))
        elif allowed:
            text = str(msg("Best of {count}: I compared {count} complete attempts at this task and applied attempt "
                           "{number} instead of the changes above ({reason}). \"Undo changes\" reverts it; the Arena "
                           "card lets you apply another attempt.", count=len(record.attempts), number=pick,
                           reason=_reason_text(picked)))
        else:
            text = str(msg("Best of {count}: attempt {number} looks better ({reason}) but was not applied; the changes "
                           "above stay. You can apply it from the Arena card.", count=len(record.attempts),
                           number=pick, reason=_reason_text(picked)))
    try:
        await _announce(services, context, transcript, model_name, text, record, emit)
    except Exception as exc:
        logger.warning("Best-of-N card not attached: %s", exc)
    return record
