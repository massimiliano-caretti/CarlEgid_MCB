"""
The distress phrase (HS6): a phrase the person chose beforehand (home_safety.distress_phrases), typed or said in a
turn, is the most reliable signal there is -- no model, an exact match. It raises a SILENT alarm (signals.py
SILENT_SOURCES): nothing is said in the room or in the answer, the turn goes on as if nothing happened, and the alert
goes to the trusted contacts only (alerts.py; a stub until HS12 / HS15).

MATCHING: case, accents, punctuation and repeated spaces are ignored; the phrase must appear WHOLE, on word
boundaries ("blue umbrella" matches "have you seen my Blue Umbrella?" but not "blue umbrellas"). A phrase shorter
than MIN_WORDS words is refused (a single common word would alarm every day). Only the index of the phrase that
matched and the channel are kept: never the words of the turn, never the phrase itself, never who wrote it.
"""

from __future__ import annotations

import logging
import re
import time
import unicodedata
from typing import Any

from engine.assistant.home_safety import monitor
from engine.assistant.home_safety.signals import Signal, switched_on

logger = logging.getLogger(__name__)

SOURCE = "distress_phrase"
KIND = "phrase"
MIN_WORDS = 2
MAX_TEXT = 4000                       # only the start of a turn is read (a pasted document is not a cry for help)
_NON_WORD = re.compile(r"[^\w]+", re.UNICODE)


def normalized(text: str) -> str:
    """Lower case, no accents, words separated by one space (punctuation dropped)."""
    plain = unicodedata.normalize("NFKD", str(text or "")).casefold()
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    return " ".join(_NON_WORD.sub(" ", plain).split())


def usable(phrases: list[str]) -> list[str]:
    """The chosen phrases that can be matched (normalized, at least MIN_WORDS words), in their order."""
    found = []
    for phrase in phrases or []:
        plain = normalized(phrase)
        found.append(plain if len(plain.split()) >= MIN_WORDS else "")
    return found


def matched(text: str, phrases: list[str]) -> int | None:
    """The index of the first chosen phrase said whole in the text, None when none is."""
    padded = f" {normalized(str(text or '')[:MAX_TEXT])} "
    for index, phrase in enumerate(usable(phrases)):
        if phrase and f" {phrase} " in padded:
            return index
    return None


def signals_of(settings: Any, text: str, channel: str, now: float) -> list[Signal]:
    """The distress signal of one turn's text ([] when no chosen phrase is in it)."""
    index = matched(text, list(getattr(settings, "distress_phrases", None) or []))
    if index is None:
        return []
    return [Signal(SOURCE, KIND, 1.0, now, labels={"phrase": index, "channel": str(channel or "chat")[:20]})]


def heard(settings: Any, data_dir: Any, text: str, channel: str, now: float | None = None) -> list[dict]:
    """The hook of a chat turn (turn_phases/prepare.py): the decisions of the turn's text, [] when off, disarmed or
    no phrase is in it. Never raises: a safety failure never breaks a turn; nothing is added to the turn."""
    if data_dir is None or not text or not monitor.enabled(settings) \
            or not switched_on(monitor.section(settings), SOURCE):
        return []
    now = time.time() if now is None else now
    try:
        found = signals_of(monitor.section(settings), text, channel, now)
        return monitor.monitor_for(data_dir).observe(settings, found, now) if found else []
    except Exception as exc:                              # never break a turn
        logger.warning("Home safety: a turn was not observed: %s", exc)
        return []


__all__ = ["KIND", "MIN_WORDS", "SOURCE", "heard", "matched", "normalized", "signals_of", "usable"]
