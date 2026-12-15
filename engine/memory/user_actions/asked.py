"""
"Remind me now and then that ..." (the owner, 2026-12-15): a reminder with no time becomes a real item of "To do for
you" BEFORE the model answers, and CarlEgid brings it up again by itself, by code, until the user marks it done.

Why in code: a reminder kept only in the model's words ("ok, I'll remind you") is a promise nobody keeps. The request
itself is the evidence, as for a callback with a time (engine/assistant/scheduler/asked_callback.py, which wins when
the message says WHEN: "ricordamelo alle 17", "domani", "tra un'ora").

  asked(text)              {"title", "every_s", "periodic"} when the message asks to be reminded of something it
                           states ("ricordami ogni tanto che ...", "ricordami di ...", "remind me now and then that
                           ...", "remind me to ...", and the same in French, Spanish, German, Portuguese, Dutch);
                           None otherwise, or when the message gives a time (a callback). "ricordati che ..."
                           (remember that) is a memory, not a reminder: never matched.
  for_turn(services, request, conversation_id)
                           the item created (OPEN, high, origin user_request, remind_every_s) and the turn note's line
                           that tells the model it is saved, so its answer confirms something true; "" when nothing is
                           asked, in an autonomous turn, an edit or a regeneration. A temporary chat keeps nothing:
                           the line says so and nothing is written.
  due(store, user_id, now) the open reminders of the user whose interval has passed since CarlEgid last showed them
  every_s(settings, freq)  the interval: "ogni giorno" / "every day" a day, "ogni settimana" / "every week" a week,
                           "ogni tanto" / "now and then" / none memory.user_action_remind_hours (default 6)

The reminder is shown as the to-do card under an answer (after_turn, turn.py), with Done / Snooze / Dismiss, at most
once per interval; when the user has not written for a day, one notification (bell + push) instead, at most once a
day (send_due_reminders).
"""

from __future__ import annotations

import logging
import re
from typing import Any

from engine.core.service_views import MemoryKnowledge
from engine.memory.user_actions.store import DAY_S, OPEN, UserActionStore, user_action_store

logger = logging.getLogger(__name__)

MAX_TITLE_CHARS = 160
DEFAULT_HOURS = 6.0

ASK_WORDS = (r"ricordami|rammentami|remind me|rappelle-moi|rappelez-moi|recuérdame|recuerdame|erinnere mich|"
             r"erinnern sie mich|lembra-me|lembre-me|me lembre|herinner me")
DAILY = (r"ogni giorno|tutti i giorni|ogni mattina|ogni sera|every day|every morning|every evening|daily|"
         r"tous les jours|chaque jour|todos los días|todos los dias|cada día|cada dia|jeden tag|täglich|"
         r"todos os dias|elke dag|dagelijks")
WEEKLY = (r"ogni settimana|una volta a settimana|every week|weekly|chaque semaine|cada semana|jede woche|"
          r"toda semana|todas as semanas|elke week")
NOW_AND_THEN = (r"ogni tanto|di tanto in tanto|ogni tanto,|spesso|periodicamente|regolarmente|now and then|"
                r"every now and then|from time to time|every so often|periodically|regularly|de temps en temps|"
                r"régulièrement|de vez en cuando|periódicamente|ab und zu|von zeit zu zeit|regelmäßig|"
                r"de vez em quando|af en toe|zo nu en dan")
FREQ = rf"(?:{DAILY}|{WEEKLY}|{NOW_AND_THEN})"
LINK = (r"che|di|del|della|dello|dei|delle|that|to|about|of|que|de|du|des|dass|daran,? dass|an|em|do|da|dat|om|"
        r"aan|eraan dat")
ASK = re.compile(rf"(?<!\w)(?:{ASK_WORDS})(?!\w)\s*(?P<freq>{FREQ})?\s*,?\s*(?P<link>{LINK})(?!\w)\s+(?P<what>.+)",
                 re.IGNORECASE | re.DOTALL)
TRAILING_FREQ = re.compile(rf"[\s,]*(?P<freq>{FREQ})[\s.!?]*$", re.IGNORECASE)
SENTENCE_END = re.compile(r"(?<=[.!?])\s|\n")

NOTE_SAVED = ("[Reminder saved by CarlEgid] The user asked to be reminded {how}: \"{title}\". It is saved in their "
              "'To do for you' list (sidebar), and CarlEgid will show it again as a card under one of its answers "
              "{when}, until they mark it done. Confirm this in one short sentence in the user's language; never "
              "promise another time or another way of reminding.")
NOTE_TEMPORARY = ("[Reminder NOT saved] The user asked to be reminded of: \"{title}\", but this is a temporary chat: "
                  "it keeps nothing, so no reminder can be kept. Say so plainly and suggest asking again in a normal "
                  "chat; never promise to remind them.")
HOW = {"daily": ("every day", "once a day"), "weekly": ("every week", "once a week"),
       "now_and_then": ("now and then", "now and then (every {hours:g} hours at most)")}


def _kind(freq: str | None) -> str:
    text = str(freq or "").lower()
    if text and re.fullmatch(rf"(?:{DAILY})", text, re.IGNORECASE):
        return "daily"
    if text and re.fullmatch(rf"(?:{WEEKLY})", text, re.IGNORECASE):
        return "weekly"
    return "now_and_then"


def every_s(settings: Any, kind: str) -> float:
    """The interval of a reminder of that kind, in seconds."""
    if kind == "daily":
        return float(DAY_S)
    if kind == "weekly":
        return float(7 * DAY_S)
    hours = getattr(getattr(settings, "memory", None), "user_action_remind_hours", DEFAULT_HOURS)
    try:
        hours = float(hours)
    except (TypeError, ValueError):
        hours = DEFAULT_HOURS
    return max(hours, 0.5) * 3600.0


def _has_time(text: str) -> bool:
    """The message says WHEN: a callback with a time (asked_callback), not a reminder now and then."""
    from datetime import datetime

    from engine.assistant.scheduler import asked_callback

    try:
        return asked_callback.asked(text, datetime.now().astimezone(), None) is not None
    except Exception:                                    # the callback parser never blocks a reminder
        return False


def asked(text: str, settings: Any = None) -> dict | None:
    """{"title", "kind", "every_s"} of the reminder the message asks for, or None (module doc)."""
    message = " ".join(str(text or "").split(" ")).strip()
    found = ASK.search(message)
    if not found or _has_time(message):
        return None
    what = SENTENCE_END.split(found.group("what").strip(), maxsplit=1)[0].strip()
    freq = found.group("freq")
    trailing = TRAILING_FREQ.search(what)
    if trailing:
        freq = freq or trailing.group("freq")
        what = what[:trailing.start()]
    what = what.strip(" \t,;:.!?\"'«»“”")
    if len(what) < 3 or what.endswith("?"):
        return None
    if len(what) > MAX_TITLE_CHARS:
        what = what[:MAX_TITLE_CHARS].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    kind = _kind(freq)
    return {"title": what[0].upper() + what[1:], "kind": kind, "every_s": every_s(settings, kind),
            "periodic": bool(freq)}


def _line(settings: Any, item: dict, kind: str) -> str:
    how, when = HOW[kind]
    hours = every_s(settings, "now_and_then") / 3600.0
    return NOTE_SAVED.format(how=how, title=item["title"], when=when.format(hours=hours))


def for_turn(services: MemoryKnowledge, request: Any, conversation_id: str | None) -> str:
    """The reminder the message asks for, saved; the turn note's line ("" when none). Never raises."""
    try:
        if getattr(request, "autonomous", False) or getattr(request, "callback", None) or \
                getattr(request, "edit_message_id", None) or getattr(request, "regenerate", False):
            return ""
        settings = getattr(services, "settings", None)
        if not bool(getattr(getattr(settings, "memory", None), "user_actions", True)):
            return ""
        found = asked(str(getattr(request, "message", "") or ""), settings)
        if found is None:
            return ""
        from engine.core import temporary_scope

        if temporary_scope.active():
            return NOTE_TEMPORARY.format(title=found["title"])
        store = user_action_store(services)
        item, created = store.create(getattr(request, "user_id", None), found["title"], priority="high", status=OPEN,
                                     conversation_id=conversation_id, origin="user_request",
                                     remind_every_s=found["every_s"])
        if not created and not item.get("remind_every_s"):
            item = store.update(item["id"], remind_every_s=found["every_s"]) or item
        store.touch([item["id"]], "last_mentioned_at")   # the confirmation is this turn's mention
        logger.info("A reminder asked in the message is saved (%s): %s", found["kind"], item["id"])
        return _line(settings, item, found["kind"])
    except Exception as exc:                              # the turn goes on; the model is told nothing was saved
        logger.warning("The reminder asked in the message was not saved: %s", exc)
        return ""


def due(store: UserActionStore, user_id: str | None, now: float) -> list[dict]:
    """Open, not snoozed reminders of the user whose interval has passed since they were last shown."""
    return [item for item in store.list(user_id, OPEN, include_snoozed=False)
            if item.get("remind_every_s") and
            now - float(item.get("last_mentioned_at") or 0) >= float(item["remind_every_s"])]


__all__ = ["ASK", "asked", "due", "every_s", "for_turn"]
