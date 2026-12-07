"""
When an open promise or question of the situation note was said, and whether the day it named is past.

Live 2026-11-17 (CarlEgid, qwen3.5:9b): the turn note kept quoting its promise "Stasera presto potrai vedere i
risultati ufficiali del Totocalcio", said at 00:07, with no date. At 13:44 an answer wished him a good evening of work
("per il tuo lavoro stasera"), and at 17:38 on Tuesday one said the results "dovrebbero uscire presto lunedì": the
quoted words carried the day they were said in, and nothing told the model that day had gone.

THE RULE (rules only, no model, no clock: the reference is the person's latest message, so the block depends only on
the stored messages and the prompt-cache contract of situation.turn_block holds):
  - an item said at least DATED_AFTER_S before the person's latest message carries its local time, "(said Tue 17/11
    00:07)";
  - its relative day words ("stasera", "domani", "lunedì", "tonight": date_words.said_dates, five languages) are read
    against the day it was said in, a night hour before NIGHT_END_HOUR counting as the day before (at 00:07 "stasera"
    is the evening just gone); when every day they name is before the latest message's day, the item says so:
    "(said Tue 17/11 00:07; the day it named, Mon 16/11, is past)". Written dates ("13 novembre") are not read here.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from engine.core.awareness.time_awareness import WEEKDAYS_SHORT, parse_iso_to_local
from engine.memory.date_words import dates_in_text, said_dates

DATED_AFTER_S = 3 * 3600.0          # an item younger than this, before the latest message, is the present
NIGHT_END_HOUR = 5                  # a night hour before this belongs to the day before ("stasera" at 00:07)


def _short(day: date) -> str:
    return f"{WEEKDAYS_SHORT[day.weekday()]} {day:%d/%m}"


def named_days(text: str, said: datetime) -> list[date]:
    """The days the item's relative words name, read against the day it was said in (written dates left out)."""
    anchor = (said - timedelta(hours=NIGHT_END_HOUR)).date() if said.hour < NIGHT_END_HOUR else said.date()
    _, days = said_dates(text, anchor)
    written = set(dates_in_text(text, anchor))
    return [day for day in days if day not in written]


def said_words(text: str, at: str, reference: str) -> str:
    """" (said Tue 17/11 00:07[; the day it named, Mon 16/11, is past])", or "" for a recent or undated item."""
    said, latest = parse_iso_to_local(at), parse_iso_to_local(reference)
    if said is None or latest is None or (latest - said).total_seconds() < DATED_AFTER_S:
        return ""
    words = f"said {_short(said.date())} {said:%H:%M}"
    days = named_days(text, said)
    if days and all(day < latest.date() for day in days):
        named = ", ".join(_short(day) for day in days)
        words += f"; the day it named, {named}, is past" if len(days) == 1 else f"; the days it named, {named}, are past"
    return f" ({words})"


__all__ = ["DATED_AFTER_S", "NIGHT_END_HOUR", "named_days", "said_words"]
