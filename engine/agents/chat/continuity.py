"""
The continuity of a live conversation (agent.conversation_continuity, agent.trim_repeat_greeting; both off by
default). The real case of 2026-10-16: in one continuous chat she opened almost every answer with "Ciao
Alex! ..." as if they had not talked for a long time (two answers two minutes apart both greeted). The
"They are back after N h: greet them warmly" line of the self (engine/assistant/personality/loops.py) is for real
returns; nothing told her when they were in the middle of a conversation.

The previous exchange is measured on the real timestamps of THIS conversation's messages: the newest message before
the person's latest message, against that message's own time (a slow answer does not make the gap longer). When it
is under agent.conversation_continuity_minutes:

  - conversation_continuity: one line in the turn, CONTINUITY_LINE -- in the self note of a personal turn (appended
    to it), else in the time orientation of the turn note (prompts.orientation_section). Both are the dynamic part
    of the request: the cached prefix never changes;
  - trim_repeat_greeting: a final answer, or the words written before a tool call (live 2026-11-22: "Ciao! ..."
    then list_directory, in the middle of a talk), that OPENS with a greeting (the GREETING_CUES of every catalog,
    optionally with the person's name, then punctuation or an emoji) loses only that leading greeting; the next
    word gets a capital letter; a greeting anywhere else is never touched. The streamed copy is replaced through
    engine/agents/loop/answer_rewrite.py, so the delivered and the saved answer are the trimmed one. Any turn the
    person reads (a coding one too: a greeting mid-conversation is wrong there as well), never a plan or a
    delegated run.

The continuity line never goes to coding or plan turns, nor to a delegated run; a message of the person that itself
opens with a greeting ("ciao CarlEgid, ...") gets neither (greeting back is natural). Off: nothing is read, the
prompts and answers are byte-identical.

  gap(messages)                     -> (seconds | None, the person's latest message)
  for_turn(services, conversation_id, excluded, self_note) -> (self note, orientation line)   the runner's hook
  trim(text, names)                 -> text without its leading greeting (unchanged when there is none)
  review(loop, turn, message_id)    -> message id                                             the loop's hook
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Any

from engine.core.i18n import cue_phrases, mark
from engine.core.service_views import ConversationStorage, SettingsView
from engine.storage.conversation_store.turn_snapshot import chat_messages

logger = logging.getLogger(__name__)

# Greetings that open a message (English; each catalog of interface/i18n has its own list)
GREETING_CUES = mark("hi|hello|hey|hiya|hi there|hello there|hey there|good morning|good afternoon|good evening|"
                     "welcome back")
CONTINUITY_LINE = ("- You are in the middle of a conversation (the last exchange was {minutes} min ago): do not greet "
                   "again, just continue.")
PUNCTUATION = r"[!¡.,;:…?？！，。、~～–—-]"
EMOJI = r"[\U0001F300-\U0001FAFF☀-➿️‍]"


def _settings(services: SettingsView) -> Any:
    return getattr(getattr(services, "settings", None), "agent", None)


def _on(services: SettingsView, name: str) -> bool:
    return bool(getattr(_settings(services), name, False))


def _threshold_s(services: SettingsView) -> float:
    return 60.0 * float(getattr(_settings(services), "conversation_continuity_minutes", 30.0) or 0.0)


def _moment(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def gap(messages: list[dict]) -> tuple[float | None, str]:
    """
    Seconds between the newest message before the person's latest message and that message (None: no earlier
    message, or no time), with the latest message's text.
    """
    index = next((i for i in range(len(messages) - 1, -1, -1) if messages[i].get("role") == "user"), None)
    if index is None:
        return None, ""
    current = _moment(messages[index].get("created_at")) or datetime.now(timezone.utc)
    earlier = [moment for moment in (_moment(item.get("created_at")) for item in messages[:index]) if moment]
    text = str(messages[index].get("content") or "")
    return (max(0.0, (current - max(earlier)).total_seconds()) if earlier else None), text


def _alternatives(phrases: tuple[str, ...] | list[str]) -> str:
    return "|".join(re.escape(phrase).replace(r"\ ", r"\s+") for phrase in sorted(set(phrases), key=len, reverse=True))


def opens_with_greeting(text: str) -> bool:
    """The text opens with a greeting word of any catalog language (the person greeted first)."""
    normal = str(text or "").replace("’", "'").lstrip(" \t\n*_¡\"'«“")
    return bool(re.match(rf"(?:{_alternatives(cue_phrases(GREETING_CUES))})(?!\w)", normal, re.IGNORECASE))


def mid_conversation(services: ConversationStorage, conversation_id: str | None) -> float | None:
    """The gap in seconds when the conversation is still going on (under the threshold), else None. Never raises."""
    try:
        if not conversation_id or getattr(services, "conversations", None) is None:
            return None
        seconds, text = gap(chat_messages(services, conversation_id))
        if seconds is None or seconds >= _threshold_s(services) or opens_with_greeting(text):
            return None
        return seconds
    except Exception as exc:
        logger.debug("Conversation continuity not measured: %s", exc)
        return None


def line(seconds: float) -> str:
    return CONTINUITY_LINE.format(minutes=max(1, round(seconds / 60)))


def for_turn(services: ConversationStorage, conversation_id: str | None, excluded: bool, self_note: str) -> tuple[str, str]:
    """
    The runner's hook: (the self note, the line for the time orientation). The line goes into the self note when
    there is one, else to the orientation; off, coding / plan (`excluded`) or not mid-conversation: (self_note, "").
    """
    if excluded or not _on(services, "conversation_continuity"):
        return self_note, ""
    seconds = mid_conversation(services, conversation_id)
    if seconds is None:
        return self_note, ""
    return (f"{self_note.rstrip()}\n{line(seconds)}", "") if self_note else (self_note, line(seconds))


def trim(text: str, names: list[str] | tuple[str, ...] = ()) -> str:
    """The answer without its leading greeting (and the person's name after it); unchanged when it does not open with
    one, or when nothing would be left."""
    greetings = _alternatives(cue_phrases(GREETING_CUES))
    called = _alternatives([name for name in names if name and name.strip()])
    name_part = rf"(?:[\s,、，]*(?:{called}))?" if called else ""
    pattern = (rf"^\s*(?:{EMOJI}\s*)*¡?\s*(?:{greetings}){name_part}"
               rf"(?:(?:\s*(?:{PUNCTUATION}|{EMOJI}))+[ \t]*|[ \t]*(?=\n))\s*")
    match = re.match(pattern, str(text or ""), re.IGNORECASE)
    if not match:
        return text
    rest = text[match.end():]
    if not rest.strip():
        return text
    return rest[0].upper() + rest[1:] if rest[0].islower() else rest


def _names(loop: Any) -> list[str]:
    """The person's display name and its first word (the user record of the turn)."""
    context, services = getattr(loop, "_ctx", None), getattr(loop, "_services", None)
    user_id = getattr(context, "user_id", None)
    users = getattr(services, "users", None)
    try:
        user = users.get(user_id) if user_id and users is not None else None
    except Exception:
        user = None
    name = str((user or {}).get("display_name") or "").strip()
    return [name, name.split()[0]] if name else []


def read_by_the_person(loop: Any) -> bool:
    """The main loop streamed to the person (a coding turn too): not plan mode, not a delegated run."""
    config, context = getattr(loop, "_config", None), getattr(loop, "_ctx", None)
    if config is None or context is None or not getattr(config, "stream_to_user", False):
        return False
    return not (getattr(context, "plan_mode", False) or getattr(context, "delegation_depth", 0))


async def review(loop: Any, turn: Any, message_id: str) -> str:
    """The loop's hook for an answer or a narration before it is saved: the message id to save it under. Never
    raises."""
    try:
        services = getattr(loop, "_services", None)
        if (not _on(services, "trim_repeat_greeting") or getattr(turn, "call_failed", False)
                or not read_by_the_person(loop)):
            return message_id
        if mid_conversation(services, getattr(getattr(loop, "_ctx", None), "conversation_id", None)) is None:
            return message_id
        text = trim(turn.content or "", _names(loop))
        if text == (turn.content or ""):
            return message_id
        from engine.agents.loop.answer_rewrite import replace_streamed

        logger.info("Repeated greeting removed from the start of the answer (mid-conversation)")
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("repeat_greeting", "leading greeting removed (mid-conversation)", problem=False)
        return await replace_streamed(loop, turn, message_id, text)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Repeated-greeting trim skipped: %s", exc)
        return message_id


__all__ = ["GREETING_CUES", "CONTINUITY_LINE", "gap", "opens_with_greeting", "mid_conversation", "line", "for_turn",
           "trim", "read_by_the_person", "review"]
