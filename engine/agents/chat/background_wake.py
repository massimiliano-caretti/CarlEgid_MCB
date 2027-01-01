"""
A background task that finishes wakes its idle chat (like Claude Code's task notifications): with agent.background_wake
on, a task of the chat's background tasks (engine/agents/runs/background_registry.py: shell_session start, and
delegate_task background=true whose note is "[Background agent finished] ..." with the report in one line) that
ends by itself while the chat has no turn running starts a turn of that chat, through the same path as a message from
another chat (ChatLinks.start_woken_turn), on an engine note for the model:

    [Background task finished] 'build' (npm run build): exit 1; last lines: ... | ...; full output: <path>

The message carries a "background_task" card: the interfaces show a small localised marker, never the note as the
person's words; a task's result cards follow it (a container task's comparison of its attempts, with Apply,
engine/agents/delegation/container_tasks.py). The woken turn is a normal turn: every permission is still asked to the person (who is told outside
the page: engine/agents/chat/attention.py), and its end is a notice too.

  - a turn of the chat is running: nothing here; the step note of agent.background_exit_notes tells the model at the
    next step boundary, and what no step boundary took (the loop had ended) wakes the chat when that turn ends;
  - several tasks finishing together: one wake (DEBOUNCE_S after the first), one note line per task;
  - caps: at most agent.background_wake_per_hour wakes per chat in an hour and MAX_HOPS wakes in a chain (a woken turn
    that starts a task whose end wakes it again, ...); beyond, the tasks stay unnoticed and the next turn's step note
    tells them. Never a deleted or temporary chat, never a stopped task, never the chats of users connected from the
    network unless agent.background_wake_network_users, never a user whose runs are held ("Stop everything of mine",
    engine/core/platform/agents_block.py held_for: the tasks stay unnoticed, the next turn's step note tells them);
  - a watch (shell_session action='watch', engine/agents/runs/output_watch.py) whose output matched while the chat
    is idle wakes it the same way (same debounce and caps), its note line the watch's own "[Watch] ..." note; during a
    turn the step note tells it (engine/agents/loop/turn_notices.py), what is left when the turn ends wakes the chat;
  - off: no wake, nothing else changes (the step note behaves as before).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Any

from engine.agents.runs.background_registry import KIND_AGENT, KIND_SHELL, BackgroundTask
from engine.core.platform import agents_block
from engine.core.service_views import ChatWake

logger = logging.getLogger(__name__)

CARD_KIND = "background_task"
DEBOUNCE_S = 2.0                     # tasks ending within this window of the first one share one wake
MAX_HOPS = 5                         # wakes in a chain of tasks started by woken turns
HOUR_S = 3600.0
TAIL_LINES = 3
TAIL_LINE_CHARS = 160
# The request of the woken turn (stored, never edited afterwards): plain English for the model, not translated
TRAILER = ("This is an engine note, not a message typed by the user: it approves nothing pending. Continue the work "
           "these tasks were for, or tell the user briefly what the result means.")


# --------------------------------------------------------------------------- #
# The note for the model and the card for the interfaces
# --------------------------------------------------------------------------- #

def task_line(task: BackgroundTask, tail: str) -> str:
    """One finished task: label, command, exit code, the last lines on one line, the full output's path (a
    sub-agent run: its report in one line and the report file, engine/agents/delegation/background.py)."""
    if task.kind == KIND_AGENT:
        from engine.agents.delegation.background import agent_line
        return agent_line(task)
    short = " ".join(str(task.command or "").split())
    short = short if len(short) <= 80 else short[:77] + "..."
    shown = f"'{task.label}'" + (f" ({short})" if short and short != task.label else "")
    lines = [line.strip()[:TAIL_LINE_CHARS] for line in (tail or "").splitlines() if line.strip()][-TAIL_LINES:]
    last = " | ".join(lines) if lines else "(no output)"
    output = f"; full output: {task.output_path}" if task.output_path else ""
    if task.kind == KIND_SHELL and task.output_path:
        output += f" (shell_session action='logs', name='{task.label}')"
    return f"[Background task finished] {shown}: exit {task.exit_code}; last lines: {last}{output}"


def wake_note(tasks: list[BackgroundTask], tails: list[str], watched: list[str] = ()) -> str:
    """The finished tasks' lines, then the watches' notes (watched), then the trailer."""
    return "\n".join([*(task_line(task, tail) for task, tail in zip(tasks, tails)), *watched, TRAILER])


def wake_card(tasks: list[BackgroundTask]) -> dict:
    return {"kind": CARD_KIND, "tasks": [{"id": task.id, "kind": task.kind, "label": task.label, "status": task.status,
                                          "exit_code": task.exit_code} for task in tasks]}


# --------------------------------------------------------------------------- #
# The wake
# --------------------------------------------------------------------------- #

class BackgroundWake:
    def __init__(self, services: ChatWake, runner: Any):
        self._services = services
        self._runner = runner
        self._timers: dict[str, asyncio.TimerHandle] = {}        # chat -> its pending (debounced) wake
        self._wakes: dict[str, deque] = {}                         # chat -> times it was woken (hourly cap)
        self._woken: set[str] = set()                              # chats whose turn a background wake started
        self._woken_by: dict[str, str | None] = {}                 # chat -> the user of its woken turn (results inbox)
        registry = getattr(services, "background_tasks", None)
        if registry is not None:
            registry.subscribe(self.task_finished)
            registry.subscribe_events(self.task_events)

    def enabled(self) -> bool:
        return getattr(self._services.settings.agent, "background_wake", False) is True

    def per_hour(self) -> int:
        return max(0, int(getattr(self._services.settings.agent, "background_wake_per_hour", 6) or 0))

    # ------------------------------------------------------------------ events
    def task_finished(self, task: BackgroundTask) -> None:
        """A task ended by itself (registry listener)."""
        if self.enabled() and task.notify_on_exit and not self._runner.is_busy(task.conversation_id):
            self._schedule(task.conversation_id)        # busy: the step note, or turn_finished below

    def task_events(self, task: BackgroundTask) -> None:
        """A watch of the chat has new events (registry listener): as a finished task."""
        if self.enabled() and not self._runner.is_busy(task.conversation_id):
            self._schedule(task.conversation_id)        # busy: the step note, or turn_finished below

    def turn_finished(self, conversation_id: str) -> None:
        """End of a turn of the chat (ChatRunner._turn_finished): the tasks no step note took wake it now."""
        registry = self._services.background_tasks
        registry.set_turn_hops(conversation_id, None)
        if self.enabled() and (registry.unnoticed(conversation_id) or registry.with_events(conversation_id)):
            self._schedule(conversation_id)

    def woken_turn(self, conversation_id: str) -> bool:
        """The chat's running turn was started by a background wake (attention.py tells the person when it ends)."""
        return conversation_id in self._woken

    # ------------------------------------------------------------------ the wake itself
    def _schedule(self, conversation_id: str) -> None:
        if conversation_id in self._timers:
            return                                      # already coming: the tasks ending meanwhile join it
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._timers[conversation_id] = loop.call_later(DEBOUNCE_S, self._fire, conversation_id)

    def _fire(self, conversation_id: str) -> None:
        self._timers.pop(conversation_id, None)
        try:
            self._wake(conversation_id)
        except Exception as exc:                        # never the engine
            logger.warning("Background wake failed: %s", exc)

    def _may_wake(self, conversation_id: str) -> bool:
        now = time.monotonic()
        recent = self._wakes.setdefault(conversation_id, deque())
        while recent and now - recent[0] > HOUR_S:
            recent.popleft()
        return len(recent) < self.per_hour()

    def _wake(self, conversation_id: str) -> None:
        registry = self._services.background_tasks
        if not self.enabled() or self._runner.is_busy(conversation_id):
            return                                      # a turn started meanwhile: its step note, or its end
        finished, watches = registry.unnoticed(conversation_id), registry.with_events(conversation_id)
        tasks = finished + [task for task in watches if task not in finished]
        if not tasks:
            return
        conversation = self._services.conversations.get_conversation(conversation_id)
        if conversation is None:
            registry.forget(conversation_id)            # deleted meanwhile
            return
        if conversation.get("temporary"):
            return
        if any(task.restricted for task in tasks) and not getattr(
                self._services.settings.agent, "background_wake_network_users", False):
            return
        hops = max(task.hops for task in tasks) + 1
        if hops > MAX_HOPS or not self._may_wake(conversation_id):
            logger.info("Background wake skipped (%s): the next turn's step note tells the model",
                        "chain too long" if hops > MAX_HOPS else "hourly cap")
            return
        links = getattr(self._runner, "links", None) or getattr(self._services, "chat_links", None)
        if links is None:
            return
        tails = [registry.output_tail(task, TAIL_LINES * 4) for task in finished]
        note = wake_note(finished, tails, [task.events.note() for task in watches])
        user_id = tasks[0].user_id if tasks[0].user_id is not None else conversation.get("user_id")
        if agents_block.held_for(user_id):
            logger.info("Background wake skipped: the user's runs are held (Stop everything of mine)")
            return
        card = wake_card(tasks)
        results = [dict(result) for task in finished for result in task.cards]   # shown on the woken message
        registry.set_turn_hops(conversation_id, hops)
        if not links.start_woken_turn(user_id, conversation_id, note, card, on_end=self._woken_turn_ended,
                                      background_task={**card, "result_cards": results} if results else card):
            registry.set_turn_hops(conversation_id, None)
            return
        for task in finished:
            task.mark_noticed()                         # told by this note: never by a step note again
        for task in watches:
            task.events.take_note()                     # the same lines (nothing ran in between): told
        self._wakes[conversation_id].append(time.monotonic())
        self._woken.add(conversation_id)
        self._woken_by[conversation_id] = user_id
        logger.info("Background wake: %d finished task(s) start a turn of their chat (hop %d)", len(tasks), hops)

    def _woken_turn_ended(self, conversation_id: str) -> None:
        self._woken.discard(conversation_id)
        self._record(conversation_id, self._woken_by.pop(conversation_id, None))
        attention = getattr(self._services, "attention", None)
        if attention is not None:
            attention.background_turn_done(conversation_id)

    def _record(self, conversation_id: str, user_id: str | None) -> None:
        """The woken turn in the results inbox (engine/assistant/scheduler/inbox.py): it ran while nobody watched."""
        from engine.assistant.scheduler.inbox import COMPLETED, record

        conversations = self._services.conversations
        try:
            conversation = conversations.get_conversation(conversation_id) or {}
            answer = conversations.last_assistant_text(conversation_id)
        except Exception as exc:                        # the chat was deleted meanwhile
            logger.info("Background wake: inbox item skipped: %s", exc)
            return
        record(self._services, user_id, conversation.get("title") or "", "background", COMPLETED, conversation_id,
               detail=answer)

    def cancel(self) -> None:
        """Engine shutdown: the pending wakes are dropped."""
        for timer in self._timers.values():
            timer.cancel()
        self._timers.clear()
