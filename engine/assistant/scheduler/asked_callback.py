"""
A message that asks to be written to / reminded at a time becomes a real callback in its chat, before the model
answers (the owner, 2026-11-06). Live 2026-11-06 15:21 (chat 00000000): "ti ricordi rimettimelo in mente ... verso
le 17 o 18" and "tra le 17 e le 18 ti ricordi di scrivermi e di incitarmi ad andare a correre" got "sono pronta" -
no tool called (qwen3.5:9b), nothing scheduled, and the promise gate (capability_check.PROMISE) saw no promise in an
answer that never said "ti scriverò". The request itself, not the answer, is the evidence.

  asked(message, now, previous)
                          {"at", "window"} when the message asks to be written to / reminded AND says when: a clock
                          time ("alle 17:30", "at 5 pm"), a window ("tra le 17 e le 18", "verso le 17 o 18": its
                          middle), a delay ("tra dieci minuti", "in an hour"), a day without a clock ("domani",
                          "domani sera", "stasera": the part of the day's hour, else the time of the chat's previous
                          callback, `previous`; live 2026-11-06 18:57 UTC "spero che tu domani mi motivi ... ad andare
                          a correre domani" after a run asked for 17-18); a named day WITH a clock is that clock on
                          that day ("tra 3 giorni alle 9:00", "domani alle 9" said at 05:00, "stasera alle 9" = 21:00;
                          L5 2026-11-11: "tra 3 giorni alle 9:00" had been scheduled for today at 9:00); None
                          otherwise (no time: the model asks)
  for_turn(services, request, conversation_id)
                          the callback scheduled (callbacks.py: once, kind "callback", one per chat) and the turn
                          note's line saying so; "" when nothing is asked, the turn is not the owner's own chat
                          (callbacks.check), autonomous, an edit or a regeneration
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any

from engine.assistant.scheduler import callbacks
from engine.core.service_views import Scheduling

logger = logging.getLogger(__name__)

# asking to be written to, reminded, called back, pushed to do something later (Italian, English)
ASK = re.compile(
    r"\b(?:ricordami|ricordarmi|ricordamelo|rimettimelo in mente|rammentami|avvisami|scrivimi|riscrivimi|richiamami|"
    r"chiamami|mandami un messaggio|incitami|spronami|ricordati di (?:scrivermi|dirmelo|dirmi|avvisarmi|"
    r"chiamarmi|ricordarmelo|incitarmi)|ti ricordi (?:di )?(?:scrivermi|dirmelo|dirmi|avvisarmi|chiamarmi|"
    r"rimettermelo|ricordarmelo|incitarmi)|remind me|write to me|text me|ping me|message me|call me(?: back)?|"
    r"get back to me|nudge me|motivami|svegliami|"
    r"mi (?:motivi|motiverai|inciti|inciterai|sproni|spronerai|chiami|chiamerai|scrivi|scriverai|svegli|sveglierai|"
    r"ricordi|ricorderai)(?! (?:di te|che))|motivate me|wake me)\b", re.IGNORECASE)
# a later day said without a clock: its part of the day's hour, else the previous callback's time of the chat
DAY = re.compile(r"\b(dopodomani|domani|stasera|stanotte|tomorrow|tonight)(?:\s+(mattina|pomeriggio|sera|"
                 r"morning|afternoon|evening))?\b", re.IGNORECASE)
PART_HOURS = {"mattina": 9, "morning": 9, "pomeriggio": 15, "afternoon": 15, "sera": 20, "evening": 20,
              "stasera": 20, "tonight": 20, "stanotte": 22}
LATER_PARTS = ("pomeriggio", "afternoon", "sera", "evening", "stasera", "tonight")   # their clock is after noon
_HOUR = r"(\d{1,2})(?:[:.](\d{2}))?"
WINDOW = re.compile(rf"\b(?:tra|fra|between)\s+(?:le\s+)?{_HOUR}\s+(?:e|and)\s+(?:le\s+)?{_HOUR}\b|"
                    rf"\b(?:verso|intorno alle|around)\s+(?:le\s+)?{_HOUR}\s+(?:o|or)\s+(?:le\s+)?{_HOUR}\b",
                    re.IGNORECASE)
AT = re.compile(rf"\b(?:alle|verso le|intorno alle|per le|at|around|by)\s+{_HOUR}\s*(am|pm)?\b", re.IGNORECASE)
NUMBERS = {"un": 1, "una": 1, "uno": 1, "a": 1, "an": 1, "one": 1, "due": 2, "two": 2, "tre": 3, "three": 3,
           "cinque": 5, "five": 5, "dieci": 10, "ten": 10, "quindici": 15, "fifteen": 15, "venti": 20, "twenty": 20,
           "trenta": 30, "thirty": 30, "mezz": 30, "mezza": 30, "half an": 30, "quattro": 4, "four": 4, "sei": 6,
           "six": 6, "sette": 7, "seven": 7, "otto": 8, "eight": 8, "nove": 9, "nine": 9}
DELAY = re.compile(r"\b(?:tra|fra|in)\s+(\d+|un|una|uno|a|an|one|due|two|tre|three|cinque|five|dieci|ten|quindici|"
                   r"fifteen|venti|twenty|trenta|thirty|mezz|half an)'?\s*(minut\w*|or[ae]|hours?|ora|minutes?)\b",
                   re.IGNORECASE)
# a later day by count (L5 2026-11-11: "ricordami tra 3 giorni alle 9:00" was scheduled for TODAY at 9:00)
DAYS = re.compile(r"\b(?:tra|fra|in)\s+(\d+|un|una|uno|a|an|one|due|two|tre|three|quattro|four|cinque|five|sei|six|"
                  r"sette|seven|otto|eight|nove|nine|dieci|ten|quindici|fifteen)'?\s*(giorn[oi]|days?|settiman[ae]|"
                  r"weeks?)\b", re.IGNORECASE)
LINE = ("- A callback is now scheduled in this chat for {at} (they asked to be written to then): it is set, I will "
        "write to them first at that time. Tell them so in a few words; promise nothing else.")
TITLE = "Richiamo richiesto: {what}"


def _clock(hour: str, minute: str | None, now: datetime, suffix: str | None = None) -> datetime | None:
    h, m = int(hour), int(minute or 0)
    if suffix and suffix.lower() == "pm" and h < 12:
        h += 12
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return None
    moment = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if moment > now:
        return moment
    if h < 12 and not suffix and moment + timedelta(hours=12) > now:   # "alle 5" said at 14:00: the afternoon's
        return moment + timedelta(hours=12)
    return moment + timedelta(days=1)


def _offset(text: str) -> tuple[int, str] | None:
    """The days ahead the message names ("tra 3 giorni", "in a week", "domani", "stasera") and its part of the day
    ("domani sera": "sera"; "" for none); None when it names no day."""
    count = DAYS.search(text)
    if count:
        amount = int(count.group(1)) if count.group(1).isdigit() else NUMBERS.get(count.group(1).lower(), 0)
        weeks = count.group(2).lower().startswith(("settiman", "week"))
        return (amount * 7 if weeks else amount, "") if amount > 0 else None
    found = DAY.search(text)
    if not found:
        return None
    word = found.group(1).lower()
    days = 2 if word == "dopodomani" else 1 if word in ("domani", "tomorrow") else 0
    return days, (found.group(2) or "").lower() or (word if word in PART_HOURS else "")


def _on(now: datetime, days: int, hour: str, minute: str | None, suffix: str | None = None) -> datetime | None:
    """That clock time on the day `days` ahead (a named day never rolls to the next one); None if invalid or past."""
    h, m = int(hour), int(minute or 0)
    if suffix and suffix.lower() == "pm" and h < 12:
        h += 12
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return None
    moment = (now + timedelta(days=days)).replace(hour=h, minute=m, second=0, microsecond=0)
    return moment if moment > now else None


def _day(offset: tuple[int, str], now: datetime, previous: datetime | None) -> datetime | None:
    """A named day without a clock: its part of the day's hour, else the previous callback's time of the chat."""
    days, part = offset
    hour = PART_HOURS.get(part)
    if hour is None and previous is None:
        return None
    clock = (str(hour), None) if hour is not None else (str(previous.hour), str(previous.minute))
    return _on(now, days, *clock)


def asked(message: str, now: datetime, previous: datetime | None = None) -> dict | None:
    """When the message asks to be written to (see the module docstring); None without both a request and a time."""
    text = str(message or "")
    if not ASK.search(text):
        return None
    offset = _offset(text)
    window = WINDOW.search(text)
    if window:
        groups = [g for g in window.groups()]
        first = groups[0:2] if groups[0] else groups[4:6]
        second = groups[2:4] if groups[0] else groups[6:8]
        if offset is None:
            start, end = _clock(first[0], first[1], now), _clock(second[0], second[1], now)
        else:
            start, end = _on(now, offset[0], *first), _on(now, offset[0], *second)
        if start and end:
            end = end if end > start else end + timedelta(days=1)
            middle = start + (end - start) / 2
            return {"at": middle.replace(second=0, microsecond=0), "window": (start, end)}
    delay = DELAY.search(text)
    if delay and offset is None:
        amount = int(delay.group(1)) if delay.group(1).isdigit() else NUMBERS.get(delay.group(1).lower(), 0)
        unit = delay.group(2).lower()
        minutes = amount if unit.startswith("minut") else amount * 60
        if delay.group(1).lower() in ("mezz", "half an"):
            minutes = 30
        if minutes > 0:
            return {"at": (now + timedelta(minutes=minutes)).replace(second=0, microsecond=0), "window": None}
    at = AT.search(text)
    if at:
        suffix = at.group(3) or ("pm" if offset and offset[1] in LATER_PARTS else None)   # "stasera alle 9": 21
        moment = _clock(at.group(1), at.group(2), now, suffix) if offset is None or offset[0] == 0 and \
            not offset[1] else _on(now, offset[0], at.group(1), at.group(2), suffix)
        if moment:
            return {"at": moment, "window": None}
    moment = _day(offset, now, previous) if offset else None
    return {"at": moment, "window": None} if moment else None


def _previous(services: Scheduling, user: Any, conversation_id: str | None) -> datetime | None:
    """The time of this chat's latest callback (sent or pending), local: the hour "domani" repeats."""
    try:
        found = [task for task in services.scheduler.tasks.list(user)
                 if task.get("kind") == callbacks.CALLBACK and task.get("conversation_id") == conversation_id]
        latest = max(found, key=lambda task: str(task.get("created_at") or ""), default=None)
        at = ((latest or {}).get("schedule") or {}).get("at")
        return datetime.fromisoformat(str(at)) if at else None
    except Exception:                                    # no store: no previous time
        return None


def for_turn(services: Scheduling, request: Any, conversation_id: str | None) -> str:
    """The callback the message asks for, scheduled; the note line ("" when none). Never raises."""
    try:
        if getattr(request, "autonomous", False) or getattr(request, "callback", None) or \
                getattr(request, "edit_message_id", None) or getattr(request, "regenerate", False):
            return ""
        now = datetime.now().astimezone()
        previous = _previous(services, getattr(request, "user_id", None), conversation_id)
        found = asked(str(getattr(request, "message", "") or ""), now,
                      previous.replace(tzinfo=now.tzinfo) if previous and previous.tzinfo is None else previous)
        if found is None:
            return ""
        at = found["at"].strftime("%Y-%m-%dT%H:%M")
        context = type("Asked", (), {"restricted": bool(getattr(request, "restricted", False)),
                                     "conversation_id": conversation_id, "delegation_depth": 0})()
        if callbacks.check(context, "once", {"at": at}):
            return ""
        user = getattr(request, "user_id", None)
        callbacks.replace_pending(services, user, conversation_id)
        what = " ".join(str(getattr(request, "message", "")).split())[:300]
        services.scheduler.tasks.create(user, TITLE.format(what=what[:60]), callbacks.CALLBACK, what, "once",
                                        {"at": at}, conversation_id=conversation_id)
        logger.info("A callback asked in the message is scheduled for %s", at)
        return LINE.format(at=found["at"].strftime("%d/%m %H:%M") if found["at"].date() != now.date()
                           else found["at"].strftime("%H:%M"))
    except Exception as exc:                             # the turn goes on: the promise gate still checks the answer
        logger.warning("The callback asked in the message was not scheduled: %s", exc)
        return ""


__all__ = ["ASK", "LINE", "asked", "for_turn"]
