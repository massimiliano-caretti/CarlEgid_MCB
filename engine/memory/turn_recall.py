"""
The memories of a turn: the search, helped by the dates the request names (memory.dated_recall).

"domani" gets its absolute date added to the query, and the memories that WRITE that date join the results whatever
their similarity: a vector of "sai cosa facciamo domani ?" is not near "31 ottobre", with the date added or without.
A request naming no date runs the search exactly as before. memory.name_corrections: engine/memory/name_corrections.py.
memory.dated_memory (EV-4, engine/memory/memory_dating.py): expired facts out, old ones "as of", a past period's text.
"""

from __future__ import annotations

import logging
from datetime import date

from engine.memory.date_words import date_forms, said_dates, written_dates
from engine.memory.name_corrections import corrections_in, with_corrected_names

logger = logging.getLogger(__name__)

MAX_DATED_HITS = 3


def dated_query(text: str, language: str, days: list[date]) -> str:
    """The request with the absolute dates it means added (the words of the person stay as they are)."""
    return f"{text}\n{'; '.join(form for day in days for form in date_forms(day, language))}" if days else text


def memories_on(memories: list[dict], days: list[date]) -> list[dict]:
    """The memories writing one of the days, confirmed then newest first."""
    wanted = set(days)
    hits = [memory for memory in memories
            if wanted & {when for when, _ in written_dates(f"{memory.get('description')}\n{memory.get('content')}",
                                                           written_anchor(memory))}]
    return sorted(hits, key=lambda m: (bool(m.get("confirmed", 1)), str(m.get("updated_at") or "")), reverse=True)


def written_anchor(memory: dict) -> date:
    """A date with no year is the next one after the memory was written."""
    try:
        return date.fromisoformat(str(memory.get("created_at") or "")[:10])
    except ValueError:
        return date.today()


async def recall(long_term, settings, text: str, top_k: int, min_similarity: float, user_id: str | None,
                 today: date | None = None) -> list[dict]:
    language, days = said_dates(text, today or date.today()) if getattr(settings, "dated_recall", True) else ("", [])
    found = await long_term.search(dated_query(text, language, days), top_k, min_similarity, user_id=user_id)
    try:
        stored = long_term.dated_memories(user_id) if days or getattr(settings, "name_corrections", True) else []
        if days:
            # an exact match: the budget of the turn ranks it first
            dated = [{**memory, "score": 1.0} for memory in memories_on(stored, days)[:MAX_DATED_HITS]]
            known = {memory.get("id") for memory in dated}
            found = (dated + [memory for memory in found if memory.get("id") not in known])[:top_k]
        if getattr(settings, "name_corrections", True):
            found = with_corrected_names(found, corrections_in(stored))
        if getattr(settings, "dated_memory", False):
            from engine.memory.memory_dating import for_turn

            found = for_turn(long_term, found, text, user_id, today or date.today())
    except Exception as exc:              # a help: the search's result stands
        logger.warning("Dated recall skipped: %s", exc)
    return found


__all__ = ["dated_query", "memories_on", "recall", "written_anchor"]
