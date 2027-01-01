"""
A scheduled run cut by a crash or a power failure (never by a normal restart, which waits for the runs) is due again at
the next start. What it had already done must not be done twice: the mail sent, the event added.

  started()        before the run: the task's status "running" and its chat, on disk (without them a first run leaves
                   no trace of where it was)
  request()        the turn of a run: a fresh one; or, when the last run of this task was cut after an action with side
                   effects, that turn RESUMED (engine/agents/runs/turn_journal.py): the model is told what was done and
                   an exact repeat asks, which nobody answers in an unattended run (REPEAT_FIELD)
  refuse_repeat()  a recipe has several turns, so there is no single one to resume: one with pre-approved tools is not
                   started over by itself, its owner is told
  settle()         at the engine's start: a cut run that is not due again ("Run now") no longer reads "running"

A run cut before any action with side effects starts over as before: nothing can be done twice.
"""

from __future__ import annotations

import dataclasses
import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

from engine.core.i18n import msg

if TYPE_CHECKING:
    from engine.assistant.scheduler.scheduler_service import SchedulerService
    from engine.assistant.scheduler.task_store import TaskStore

logger = logging.getLogger(__name__)

RUNNING = "running"
CUT = "interrupted by a restart"


def started(tasks: "TaskStore", task: dict, conversation_id: str | None) -> None:
    if task.get("id"):                     # a run that is not a stored task has no row, and is never due again
        tasks.mark_started(task["id"], RUNNING, conversation_id)


def _acted(runner: Any, conversation_id: str) -> bool:
    """The chat's last turn was cut after (or during) an action with side effects."""
    journal = getattr(runner, "journal", None)
    if journal is None or journal.interrupted_turn(conversation_id) is None:
        return False
    state = (journal.saved_task_state(conversation_id) or {}).get("state") or {}
    return bool(state.get("side_effects") or state.get("pending_side_effects"))


def request(scheduler: "SchedulerService", task: dict, fresh: Any) -> Any:
    """The turn to run for this task (see the module docstring); the run is recorded as started."""
    cut = task.get("last_status") == RUNNING and _acted(scheduler._runner, fresh.conversation_id)
    started(scheduler.tasks, task, fresh.conversation_id)
    if not cut:
        return fresh
    logger.warning("Scheduled task %r: its last run was cut after some actions, resumed instead of started over",
                   task.get("title"))
    return dataclasses.replace(fresh, message="", resume=True)


def refuse_repeat(tasks: "TaskStore", task: dict) -> None:
    if task.get("last_status") == RUNNING and task.get("allowed_tools"):
        raise RuntimeError(msg("The last run was cut by a restart and may have done part of its actions: check its "
                               "chat, then run it again yourself if needed"))
    started(tasks, task, None)


def due_chats(tasks: "TaskStore") -> set[str]:
    """The chats of the cut runs due again: their next run answers there, nobody else (auto_resume.py)."""
    return {str(task["conversation_id"]) for task in tasks.due(datetime.now().astimezone())
            if task.get("last_status") == RUNNING and task.get("conversation_id")}


def settle(tasks: "TaskStore") -> None:
    """Never raises: a status line is not worth a scheduler that does not start."""
    try:
        tasks.settle_cut_runs(RUNNING, CUT)
    except Exception as exc:
        logger.warning("Cut runs not settled: %s", exc)


__all__ = ["CUT", "RUNNING", "due_chats", "refuse_repeat", "request", "settle", "started"]
