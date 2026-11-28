"""
A callback the person asked for ("richiamami tra dieci minuti", "write to me again in an hour"): at the given time
CarlEgid writes to the person FIRST, in the SAME chat, as a real turn of the model (owner's decision PD32,
2026-10-13). Found live: the model promised "I'll call you back in ten minutes" and nothing could ever happen --
a reminder is only a notification and an agent_task runs in a chat of its own.

Created by schedule_task (kind "callback"), only from an owner's chat, only "once", at most MAX_AHEAD_S ahead; one
pending callback per chat (a new one replaces the old). At its time (run()):

  - the person already wrote in that chat after asking: nothing is sent (they came back on their own);
  - otherwise one turn runs in the chat with the model and language of the chat's last turn. Its request is a
    stored message with a "callback" card (the interfaces draw it as a small marker, never as the person's words)
    whose text tells the model what was promised and that nobody typed anything; the turn is unattended (no
    question tools) and it teaches the memory nothing;
  - the person is told: a notification (push too) and a notice for the chat's open tab / VS Code panel, which
    redraws the chat.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage, Scheduling

if TYPE_CHECKING:
    from engine.assistant.scheduler.scheduler_service import RunningJob, SchedulerService

logger = logging.getLogger(__name__)

CALLBACK = "callback"                  # the task kind and the card kind of its request message
# the unattended iterations' own messages in the chat: never the person writing again (review 2026-10-29)
AUTOMATIC_PREFIXES = ("[Loop iteration ", "[Goal iteration ")
MAX_AHEAD_S = 24 * 3600                # a callback is for later today, not a calendar
# the person "came back on their own" only by writing near its time: a message hours before a callback set for 17:30
# never cancels it (live 2026-11-06: asked at 15:22 for 17-18, he went on chatting until 15:28)
COME_BACK_S = 30 * 60
NOTIFICATION_CHARS = 200
# The request of the callback turn (stored, never edited afterwards): plain English for the model, not translated
NOTE = ("[Callback the person asked for -- they did not type anything new] At {asked} the person asked you to write "
        "to them again in this chat at about {due}; it is now {now}. Write to them now, first, as you promised "
        "(what they asked: \"{prompt}\"). Keep it short and warm, in the language of the chat; they may still be "
        "busy, so do not ask something that needs an answer at once.")


def check(context: Any, schedule_type: str, schedule: dict) -> str:
    """Why this callback cannot be scheduled ("" = it can): an owner's chat, once, within MAX_AHEAD_S."""
    if getattr(context, "restricted", False) or getattr(context, "delegation_depth", 0):
        return "a callback can be scheduled only in the owner's own chat"
    if not getattr(context, "conversation_id", None):
        return "a callback needs the chat it was asked in"
    if schedule_type != "once":
        return "a callback runs once: use schedule_type 'once' with {'at': 'YYYY-MM-DDTHH:MM'}"
    try:
        moment = datetime.fromisoformat(str((schedule or {}).get("at") or ""))
    except ValueError:
        return "schedule.at must be a local time 'YYYY-MM-DDTHH:MM'"
    if moment.tzinfo is None:
        moment = moment.astimezone()
    if (moment - datetime.now().astimezone()).total_seconds() > MAX_AHEAD_S:
        return "a callback is at most 24 hours ahead: for later use a reminder"
    return ""


def replace_pending(services: Scheduling, user_id: str | None, conversation_id: str) -> None:
    """One pending callback per chat: the earlier one of this chat is removed (the person asked again)."""
    tasks = services.scheduler.tasks
    for task in tasks.list(user_id):
        if task["kind"] == CALLBACK and task.get("conversation_id") == conversation_id and task.get("enabled"):
            tasks.delete(task["id"], user_id)


def pending(services: Scheduling, user_id: str | None, conversation_id: str | None) -> dict | None:
    """The chat's callback still to come (None when there is none)."""
    store = getattr(getattr(services, "scheduler", None), "tasks", None)
    if store is None or not conversation_id:
        return None
    return next((task for task in store.list(user_id) if task["kind"] == CALLBACK and task.get("enabled")
                 and task.get("conversation_id") == conversation_id), None)


def _local(iso: str | None) -> str:
    try:
        return datetime.fromisoformat(str(iso)).astimezone().strftime("%H:%M")
    except (TypeError, ValueError):
        return "?"


def came_back(services: ConversationStorage, conversation_id: str, since_iso: str, due_iso: str | None = None) -> bool:
    """The person wrote in the chat after asking for the callback, within COME_BACK_S of its time (the callback is
    not needed any more)."""
    try:                                             # the messages' created_at: UTC, "+00:00", to the second
        since = datetime.fromisoformat(since_iso).astimezone(timezone.utc)
        if due_iso:
            since = max(since, datetime.fromisoformat(str(due_iso)).astimezone(timezone.utc)
                        - timedelta(seconds=COME_BACK_S))
        since_iso = since.isoformat(timespec="seconds")
    except ValueError:
        pass
    messages = services.conversations.list_messages(conversation_id)
    return any(item["role"] == "user" and str(item.get("created_at") or "") > since_iso
               and not any((card or {}).get("kind") == CALLBACK for card in item.get("attachments") or [])
               and not str(item.get("content") or "").startswith(AUTOMATIC_PREFIXES)   # a loop / goal iteration
               for item in messages)


def _chat_options(services: Scheduling, conversation_id: str) -> dict:
    """The model, language, effort and persona of the chat's last turn (the callback continues that chat)."""
    store = getattr(services, "task_store", None)
    run = store.latest_run(conversation_id) if store is not None else None
    options = (run or {}).get("options") or {}
    return options if isinstance(options, dict) else {}


def request_for(task: dict, conversation_id: str, options: dict, now: datetime) -> Any:
    from engine.agents.chat.request import ChatTurnRequest

    asked = _local(task.get("created_at"))
    due = _local(task.get("next_run_at"))
    prompt = str(task.get("prompt") or task.get("title") or "").strip()[:300]
    note = NOTE.format(asked=asked, due=due, now=now.strftime("%H:%M"), prompt=prompt)
    effort = options.get("effort") if options.get("effort") in ("fast", "normal", "deep") else "normal"
    return ChatTurnRequest(
        conversation_id=conversation_id, message=note, user_id=task["user_id"], model=options.get("model") or None,
        language=options.get("language") or None, effort=effort, persona=options.get("persona") or None,
        autonomous=True,                       # unattended: nobody is there to answer a question
        callback={"kind": CALLBACK, "asked_at": asked, "due": due},
    )


async def run(scheduler: "SchedulerService", task: dict, running: "RunningJob") -> tuple[str | None, str]:
    """The callback's turn in its chat; returns (chat, status). Nothing is sent when the person came back first."""
    services = scheduler._services
    conversation_id = task.get("conversation_id")
    conversation = services.conversations.get_conversation(conversation_id) if conversation_id else None
    if not conversation:
        return None, "not sent: the chat no longer exists"
    if came_back(services, conversation_id, str(task.get("created_at") or ""), task.get("next_run_at")):
        return conversation_id, "not needed: the person wrote first"
    if not scheduler._runner:
        raise RuntimeError("engine not ready")
    request = request_for(task, conversation_id, _chat_options(services, conversation_id), datetime.now().astimezone())
    report = await scheduler._consume(scheduler._runner.stream_turn(request), task, running)
    from engine.agents.chat.interlocutors import answerer_name     # CHS-2: the chat's side names who wrote

    scheduler.tasks.notify(task["user_id"], msg("💬 {assistant} wrote to you", assistant=answerer_name(services, conversation_id)),
                           report[:NOTIFICATION_CHARS] or task["title"],
                           conversation_id)
    links = getattr(services, "chat_links", None)
    if links is not None and report:
        last = next((item for item in reversed(services.conversations.list_messages(conversation_id))
                     if item["role"] == "assistant"), None)
        if last is not None:
            links.add_notice(conversation_id, {"kind": CALLBACK, "message": last})
    return conversation_id, "sent"
