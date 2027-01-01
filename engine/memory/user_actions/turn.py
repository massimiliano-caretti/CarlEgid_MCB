"""The to-do note of a turn, the items an answer proposes, and the reminders."""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING

from engine.core.i18n import msg
from engine.core.service_views import ChatAgenda, ChatMemory, MemoryKnowledge
from engine.memory.user_actions.store import (
    NOTE_MAX_ITEMS,
    NOTE_TITLE,
    OPEN,
    PROPOSED,
    REMIND_INTERVAL_S,
    DAY_S,
    action_card,
    enabled,
    logger,
    user_action_store,
)
from engine.memory.user_actions.detect import detect_handoffs, is_remind_request, is_todo_question
from engine.memory.user_actions.probes import KINDS, probe
from engine.storage.conversation_store.turn_snapshot import chat_messages

if TYPE_CHECKING:
    from engine.memory.user_actions.store import UserActionStore


# --------------------------------------------------------------------------- #
# Turn note (first turn of a chat / "what's left?")
# --------------------------------------------------------------------------- #

def _line(item: dict, detection: dict | None) -> str:
    parts = [f"- [{item.get('priority', 'normal')}] {item.get('title')}"]
    if item.get("command"):
        command = item["command"].replace("\n", " ; ")
        parts.append(f" — command: `{command[:200]}`")
    if item.get("why"):
        parts.append(f" — why: {item['why'][:160]}")
    if item.get("due"):
        parts.append(f" — due {item['due']}")
    if detection and detection.get("done"):
        parts.append(f" — CarlEgid detected it may be done ({detection.get('reason')}): ask the user to confirm")
    return "".join(parts)


def turn_note(services: MemoryKnowledge, user_id: str | None, user_text: str, first_turn: bool,
              restricted: bool = False) -> str:
    """
    Note for the turn note (computed once before the first request of the turn): the open items when the user asks
    what is left, or the open HIGH-priority items not mentioned in the last day on the first turn of a chat.
    "" when there is nothing to say. Items of the unsolicited note are marked as mentioned (once a day at most).
    """
    if not enabled(services):
        return ""
    store = user_action_store(services)
    asked = is_todo_question(user_text)
    if not asked and not first_turn:
        return ""
    now = time.time()
    items = store.list(user_id, OPEN, include_snoozed=asked)
    if not asked:
        items = [i for i in items if i.get("priority") == "high"
                 and now - float(i.get("last_mentioned_at") or 0) >= REMIND_INTERVAL_S]
    if not items:
        if asked:
            return f"{NOTE_TITLE}\nThe user's to-do list is empty: nothing is waiting for them."
        return ""
    lines = []
    for item in items[:NOTE_MAX_ITEMS]:
        detection = (_cached_detection(item, getattr(services, "settings", None))
                     if not restricted and item.get("check") else None)
        lines.append(_line(item, detection))
    more = len(items) - NOTE_MAX_ITEMS
    if more > 0:
        lines.append(f"- ... and {more} more (the user sees them all in the sidebar panel 'To do for you')")
    if asked:
        guide = ("The user asked what is left for them to do: list these items briefly (commands in code blocks), "
                 "highest priority first. They can mark them done in the sidebar panel 'To do for you'.")
    else:
        guide = ("Open high-priority items the user still has to do. Mention them only if they are relevant to this "
                 "request or the user asks; never repeat them in every answer.")
        store.touch([i["id"] for i in items[:NOTE_MAX_ITEMS]], "last_mentioned_at")
    return f"{NOTE_TITLE}\n{guide}\n" + "\n".join(lines)


def _cached_detection(item: dict, settings=None) -> dict | None:
    """Synchronous check without I/O beyond the file system (Ollama tuning: only the cached result)."""
    check = item.get("check") or {}
    try:
        if check.get("kind") == "ollama_tuning":
            from engine.llm.residency import ollama_tuning
            cached = ollama_tuning._cache
            if cached and cached[1].get("status") == "tuned":
                return {"done": True, "reason": "Ollama tuning detected"}
            return None
        if check.get("kind") == "program" and check.get("name") and shutil.which(str(check["name"])):
            return {"done": True, "reason": f"{check['name']} is on PATH"}
        if check.get("kind") == "path" and check.get("path") and Path(str(check["path"])).expanduser().exists():
            return {"done": True, "reason": f"{check['path']} exists"}
        if check.get("kind") in KINDS:
            outcome = probe(check, settings)
            return {"done": True, "reason": outcome[0].format(**outcome[1])} if outcome else None
    except Exception:
        return None
    return None


# --------------------------------------------------------------------------- #
# Post-turn: proposals and direct creation
# --------------------------------------------------------------------------- #

async def after_turn(services: ChatMemory, conversation_id: str, user_id: str | None, user_text: str,
                     final_text: str, emit, tool_names: list[str] | None = None,
                     project_id: str | None = None, reminders: bool = True) -> list[dict]:
    """
    Hand-offs of the final answer -> proposal cards ("Add to your to-do list?"); an explicit "remind me" creates the
    items directly (from this answer or, when it has none, from the previous one). Items the model already recorded
    with add_user_action this turn are not proposed again. Returns the items created / proposed.
    """
    if not enabled(services):
        return []
    store = user_action_store(services)
    if reminders:                                      # never under a scheduled turn: the user is not there
        await _reminder_cards(services, store, conversation_id, user_id, user_text, emit)
    if "add_user_action" in (tool_names or []):
        return []                                      # the model recorded the items itself (with their cards)
    remind = is_remind_request(user_text)
    messages = chat_messages(services, conversation_id)
    last_assistant = next((m for m in reversed(messages) if m["role"] == "assistant"), None)
    handoffs = detect_handoffs(final_text)
    source_message = last_assistant
    if remind and not handoffs:
        last_user_index = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=-1)
        previous = next((m for m in reversed(messages[:last_user_index]) if m["role"] == "assistant"), None) \
            if last_user_index > 0 else None
        if previous is not None:
            handoffs, source_message = detect_handoffs(previous.get("content") or ""), previous
    if not handoffs:
        return []
    raw_mode = getattr(services.settings.memory, "user_action_detection", "propose")
    # An unquoted `off` in YAML arrives as False (and `no`/`false` too): it means off, not the default
    mode = "off" if raw_mode is False or str(raw_mode).strip().lower() in ("off", "false", "no", "0") else "propose"
    if mode == "off" and not remind:
        return []
    results = []
    for handoff in handoffs:
        status = OPEN if remind else PROPOSED
        item, created = store.create(
            user_id, handoff["title"], details=handoff.get("details", ""), command=handoff.get("command", ""),
            priority="high" if handoff.get("sudo") else "normal", status=status, conversation_id=conversation_id,
            message_id=(source_message or {}).get("id"), project_id=project_id,
            origin="user_request" if remind else "detector")
        if not created and not remind:
            continue                                   # already listed, proposed, dismissed or done: no new card
        results.append(item)
        card = action_card(item)
        if last_assistant is not None:
            try:
                services.conversations.append_attachment(last_assistant["id"], card)
            except Exception as exc:                   # the card is a help: never breaks the turn
                logger.warning("To-do card not stored: %s", exc)
        if emit is not None:
            from engine.core import stream_events
            await emit(stream_events.attachment(card))
    return results


async def _reminder_cards(services: ChatMemory, store: UserActionStore, conversation_id: str, user_id: str | None,
                          user_text: str, emit) -> None:
    """The reminders asked "now and then" (asked.py), as cards under this answer: the one saved by this message
    ("saved") and those whose interval has passed ("due"), each at most once per interval. Code, not the model:
    a reminder is shown whatever the answer says. A temporary chat shows none (it keeps nothing)."""
    from engine.core import temporary_scope
    from engine.memory.user_actions import asked

    if temporary_scope.active():
        return
    now = time.time()
    found = asked.asked(user_text, getattr(services, "settings", None))
    saved = [item for item in store.list(user_id, OPEN, include_snoozed=True)
             if found and item.get("remind_every_s") and item.get("title") == found["title"]][:1]
    due = [item for item in asked.due(store, user_id, now) if item["id"] not in {i["id"] for i in saved}]
    shown = [(item, "saved") for item in saved] + [(item, "due") for item in due[:NOTE_MAX_ITEMS]]
    if not shown:
        return
    messages = chat_messages(services, conversation_id)
    last_assistant = next((m for m in reversed(messages) if m["role"] == "assistant"), None)
    for item, reason in shown:
        card = {**action_card(item), "reminder": reason}
        if last_assistant is not None:
            try:
                services.conversations.append_attachment(last_assistant["id"], card)
            except Exception as exc:                   # the card is a help: never breaks the turn
                logger.warning("Reminder card not stored: %s", exc)
        if emit is not None:
            from engine.core import stream_events
            await emit(stream_events.attachment(card))
    store.touch([item["id"] for item, _ in shown], "last_mentioned_at")


# --------------------------------------------------------------------------- #
# Reminders of due items (scheduler system job) and the one-time seed
# --------------------------------------------------------------------------- #

def due_reminders(store: UserActionStore, now: float | None = None) -> list[dict]:
    """Open, not snoozed items whose due date has come and that were not reminded in the last day; and the reminders
    asked "now and then" (asked.py) not shown in a chat for a day (the user is not writing), once a day at most."""
    now = time.time() if now is None else now
    due = []
    for user_id in store.user_ids():
        for item in store.list(user_id, OPEN, include_snoozed=False):
            if now - float(item.get("last_reminded_at") or 0) < REMIND_INTERVAL_S:
                continue
            if item.get("due_ts") is not None and float(item["due_ts"]) <= now:
                due.append(item)
            elif item.get("remind_every_s") and \
                    now - float(item.get("last_mentioned_at") or 0) >= max(float(item["remind_every_s"]), DAY_S):
                due.append(item)
    return due


async def send_due_reminders(services: ChatAgenda, now: float | None = None) -> int:
    """One notification (bell + push to subscribed devices) per due item, at most once a day per item."""
    if not enabled(services):
        return 0
    store = user_action_store(services)
    scheduler = getattr(services, "scheduler", None)
    items = due_reminders(store, now)
    if not items or scheduler is None:
        return 0
    for item in items:
        body = item.get("command") or item.get("why") or item.get("details") or ""
        try:
            scheduler.tasks.notify(item.get("user_id"), msg("To do for you: {title}", title=item.get("title", "")),
                                   body[:300], item.get("conversation_id"))
        except Exception as exc:
            logger.warning("To-do reminder not sent: %s", exc)
            continue
        store.touch([item["id"]], "last_reminded_at")
    return len(items)
