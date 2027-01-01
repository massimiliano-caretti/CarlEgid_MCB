"""
Fresh restart from a task summary on long turns (agent.fresh_restart, off by default).

The mid-turn compaction (agents/task_state_compactor.py, loop/robustness.py) summarizes the task when the block
policy first trims the window inside a turn. When the context saturates AGAIN, a second compaction would summarize a
window that already starts with a summary: summaries of summaries drift from the request, and thinking longer in one
context plateaus then degrades. Instead, with agent.fresh_restart on, the window of the turn restarts:

    system prompt | restart summary | the latest step (assistant call + its tool results) verbatim

The restart summary is rebuilt from the DURABLE task state each time, never from the previous summary alone:
  - the request of the turn, verbatim (loop._request_text, else the request stored with the run);
  - the task-state export of the run (task_store.TaskStore.export_state after a checkpoint; the same parts as a crash
    resume / handoff: requirements with statuses, debugging stage, attempts log - the strategy reset's record of what
    was tried and how it ended -, todo list, files changed, test status, side effects already done);
  - the model's fresh task-state summary of this trim (same side call as a compaction: decisions, pending steps).
Without a task recorder (sub-agents, tests) the same parts are taken from the loop.

Mechanically it is the task-state message of the window (context_builder.WindowState.task_state) with the cut moved
to the latest assistant message (Transcript.restart_window): the prefix of the following steps is again stable until
the next trim. Like a strategy reset the progress counters start again and the next step re-plans (thinks, when the
model has adaptive thinking). At most MAX_RESTARTS per turn; then the plain compaction of today. A failed summary
call keeps the plain trim (as a failed compaction does). With the setting off nothing changes (byte-identical).
[Restart-from-summary: Opus 4.5 70.9 -> 77.6 SWE-bench Verified, 46.9 -> 59.1 Terminal-Bench 2.0 (Apr 2026).]
"""

from __future__ import annotations

import logging
from typing import Any

from engine.agents.loop.task_state_compactor import TASK_STATE_LABEL
from engine.agents.runs.task_store import MAX_SUMMARY_CHARS, resume_section
from engine.core.i18n import msg
from engine.llm.context.context_builder import CHARS_PER_TOKEN

logger = logging.getLogger(__name__)

MAX_RESTARTS = 3
MIN_NOTE_TOKENS = 512            # the restart summary may always take this much
NOTE_BUDGET_SHARE = 0.5          # ... and at most this share of the history budget of the window
MAX_REQUEST_CHARS = 4000

RESTART_LABEL = ("[Fresh restart of this task (system note, not written by the user): the context filled up again, "
                 "so the earlier messages of the task were replaced by this summary of its durable state. Continue the "
                 "same task from where it is: do not start over, do not repeat finished steps or actions with side "
                 "effects, re-read files you need.]")
STATE_HEADER = "Durable state of the task:"


def enabled(settings: Any) -> bool:
    from engine.agents.strategy.strategy_overrides import agent_of

    agent = agent_of(settings)                    # agent.fresh_restart, or the model's override of the turn
    return bool(getattr(agent, "fresh_restart", False)) if agent is not None else False


def due(loop) -> bool:
    """A trim after a compaction of this turn: restart instead of stacking a second compaction."""
    return (enabled(getattr(loop._services, "settings", None)) and getattr(loop, "compactions", 0) >= 1
            and getattr(loop, "restarts", 0) < MAX_RESTARTS)


def exported_state(loop) -> dict:
    """{"request", "state"} of the run: the task-store export after a checkpoint, else the parts of the loop."""
    recorder = getattr(loop, "task_recorder", None)
    if recorder is not None:
        try:
            recorder.checkpoint(loop)                       # the durable state is current
            exported = recorder.store.export_state(recorder.run_id)
            if exported:
                return exported
        except Exception as exc:
            logger.warning("Task state not exported for the fresh restart: %s", exc)
    parts: dict[str, Any] = {}
    requirements = getattr(loop, "requirements", None)
    if requirements is not None and hasattr(requirements, "to_state"):
        parts["requirements"] = requirements.to_state()
    attempts = getattr(loop, "attempts", None)
    if attempts is not None and getattr(attempts, "attempts", None):
        parts["attempts"] = attempts.to_state()
    ledger = getattr(loop, "task_ledger", None)
    if ledger is not None:
        parts["ledger"] = ledger.to_state()
    files = [str(path) for path in getattr(loop, "modified_files", None) or []]
    if files:
        parts["files_changed"] = files
    if getattr(loop, "last_test_ok", None) is not None:
        parts["verification"] = {"summary": {"tests_status": "passed" if loop.last_test_ok else "failed"}}
    return {"request": "", "state": parts}


def restart_note(request: str, exported: dict, summary: str, max_tokens: int) -> str:
    """The restart summary: label, request verbatim, durable state, the model's latest summary (capped)."""
    state = {key: value for key, value in (exported.get("state") or {}).items()
             if key not in ("compaction", "ledger")}               # the ledger is appended whole (restart())
    body = resume_section({"state": state}, header=STATE_HEADER).strip()
    request = (request or exported.get("request") or "").strip()
    if len(request) > MAX_REQUEST_CHARS:
        request = request[:MAX_REQUEST_CHARS].rstrip() + " [...]"
    latest = summary.strip()
    if latest.startswith(TASK_STATE_LABEL):
        latest = latest[len(TASK_STATE_LABEL):].strip()
    head = RESTART_LABEL + (f"\nRequest of the user:\n{request}" if request else "")
    tail = f"Your latest summary of the task:\n{latest}" if latest else ""
    limit = max(int(max_tokens * CHARS_PER_TOKEN), len(head) + len(tail) + 200)
    room = limit - len(head) - len(tail) - 4
    if body and len(body) > room:                          # the durable state yields first, the request never
        body = body[:max(0, room - 6)].rstrip() + "\n[...]"
    return "\n\n".join(part for part in (head, body, tail) if part)


async def restart(loop, state, summary: str, rebuild):
    """
    Restarts the window of the turn from the restart summary. Returns the new messages, or None when the transcript
    cannot restart (the caller then keeps the compaction). Never raises.
    """
    try:
        budget = int(getattr(state, "budget", 0) or 0)
        max_tokens = max(MIN_NOTE_TOKENS, int(NOTE_BUDGET_SHARE * budget)) if budget else MIN_NOTE_TOKENS * 4
        exported = exported_state(loop)
        note = restart_note(getattr(loop, "_request_text", "") or "", exported, summary, max_tokens)
        from engine.agents.loop.task_ledger_hooks import preserve
        note = preserve(loop, note)                        # agent.task_ledger: must-keep entries, never trimmed
        restarter = getattr(loop._transcript, "restart_window", None)
        if restarter is None or not restarter(loop._config.model, note):
            return None
        loop.restarts = getattr(loop, "restarts", 0) + 1
        # Like a strategy reset: progress is counted again and the next step re-plans
        loop._steps_without_progress = 0
        from engine.agents.loop.adaptive_thinking import MAX_QUICK_STEPS
        loop._think_quick_streak = max(getattr(loop, "_think_quick_streak", 0), MAX_QUICK_STEPS)
        logger.info("Fresh restart %d of the turn: summary of %d characters", loop.restarts, len(note))
        await loop._ctx.status(msg("Context full again: the task continues from a summary of its state"))
        loop._trace.event("fresh_restart", f"window restarted from a summary of {len(note)} characters",
                          problem=False, summary=note, restarts=loop.restarts)
        recorder = getattr(loop, "task_recorder", None)
        if recorder is not None:
            recorder.decision("fresh_restart", f"context saturated again: fresh restart {loop.restarts} from the "
                              "task summary", restarts=loop.restarts)
            # The crash resume reads the latest summary of the task from the "compaction" part
            recorder.compactions = (list(recorder.compactions) + [note[:MAX_SUMMARY_CHARS]])[-3:]
            recorder.set_part("compaction", {"summaries": list(recorder.compactions), "count": len(recorder.compactions)})
        return await rebuild()
    except Exception as exc:
        logger.warning("Fresh restart failed, compaction kept: %s", exc)
        return None
