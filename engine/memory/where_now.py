"""
Where the person is, from what they said (live 2026-11-01: home in their town since the day before, the plan in the
memories, and the Space orientation note gave the IP's "Italy (city UNCERTAIN: Rome, Turin)", so the answer said they
were in Rome).

Deterministic: a project or user memory that writes a date after it was written (a plan), passed by at most
MAX_AGE_DAYS, and names where he goes home ("ritorno a casa a <città>", "return to <town>"). It counts only when the
IP's country agrees: a memory names the place together with that country. The IP stays in the note, as what it is.
Nothing else is guessed: another plan made later without a place of arrival is not seen.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta

from engine.core.service_views import MemoryKnowledge
from engine.memory.date_words import written_dates
from engine.memory.turn_recall import written_anchor

logger = logging.getLogger(__name__)

MAX_AGE_DAYS = 30
COUNTRY_WORDS = {"Italy": ("italy", "italia"), "France": ("france", "francia"), "Germany": ("germany", "germania"),
                 "United Kingdom": ("united kingdom", "regno unito", "england", "inghilterra"),
                 "Spain": ("spain", "spagna"), "Switzerland": ("switzerland", "svizzera"), "Austria": ("austria",),
                 "Netherlands": ("netherlands", "olanda")}
_WHY = re.compile(r"\b(?:Why|How to apply):.*", re.DOTALL)
_NAME = r"[A-Z][^\W\d_]{2,}(?:\s+[A-Z][^\W\d_]+)?"
# Multilingual data: the words of going home to a place
HOME = re.compile(rf"(?:a casa (?:a|ad|in)|(?:ritorn|torn|rientr)\w* (?:a casa )?(?:a|ad|in)|"
                  rf"back (?:home )?(?:to|at|in)|home (?:to|at|in)|return(?:s|ing)? (?:home )?to)\s+(?P<place>{_NAME})")


def words_of(country: str) -> tuple[str, ...]:
    return COUNTRY_WORDS.get(country, (country.lower(),))


def told_place(memories: list[dict], today: date, country: str) -> tuple[str, date] | None:
    """(place, day he said he would be there) of the latest plan passed, None when nothing fits."""
    words = words_of(country)
    plans = []
    for memory in memories:
        if memory.get("type") not in ("project", "user"):
            continue
        anchor = written_anchor(memory)
        content = _WHY.sub("", str(memory.get("content") or ""))
        place = HOME.search(content)
        if place is None or place["place"].lower() in words:
            continue
        days = [when for when, _ in written_dates(content, anchor)
                if anchor < when <= today and when >= today - timedelta(days=MAX_AGE_DAYS)]
        if days:
            plans.append((max(days), str(memory.get("updated_at") or ""), place["place"]))
    if not plans:
        return None
    day, _, place = max(plans)
    texts = (f"{m.get('description')}\n{m.get('content')}".lower() for m in memories)
    agrees = any(place.lower() in text and any(word in text for word in words) for text in texts)
    return (place, day) if agrees else None


def summary(report, place: str, day: date) -> str:
    return (f"{place}, {report.country}, from what the user said (home from {day.isoformat()}); "
            f"IP position: {report.short()}")


def for_turn(services: MemoryKnowledge, request, report, now: datetime | None = None) -> str:
    """The note's location when the person said where he is ("" = the IP's own line). Never raises."""
    if not getattr(report, "country", "") or not request.use_memory or request.freeze_memory:
        return ""
    try:
        today = (now or datetime.now().astimezone()).date()
        found = told_place(services.long_term_memory.dated_memories(request.user_id), today, report.country)
        return summary(report, *found) if found else ""
    except Exception as exc:              # a help: the turn goes on with the IP's line
        logger.warning("Told place skipped: %s", exc)
        return ""


__all__ = ["COUNTRY_WORDS", "for_turn", "summary", "told_place", "words_of"]
