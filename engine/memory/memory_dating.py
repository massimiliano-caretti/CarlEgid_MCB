"""
Dated memory (EV-4, EV26-08): when a fact was stated, until when it holds, and what a memory said in a past period.

Recorded always (bookkeeping: nothing of it reaches a prompt while memory.dated_memory is off):
  memories.as_of        the day the fact was last stated or confirmed (a save, a change of its text, Confirm, Keep);
                        NULL = unknown: the memories of before main migration step 41 are never dated by a guess
  memories.valid_until  the day the user said it holds until ("fino al 30 giugno 2027", "until March 2027"): read
                        from the memory's text by until_of(), or set by hand in the memory panel. NULL = not said.
                        Only a limit on or after the day it was written counts ("worked there until June 2025" is a
                        past fact, not a limit)
  memory_versions       every change keeps the earlier text as a dated version, with its own as_of / valid_until

With memory.dated_memory on (turn_recall.recall, LongTermMemory.index_text, the recall tool):
  expired               a memory whose valid_until is past is left out of the turn's memories and of the index; the
                        memory panel keeps it (marked expired), the recall tool marks it
  label                 a fact stated more than AS_OF_DAYS ago is labelled "as of <day>" instead of "saved <day>";
                        one with a limit "holds until <day>" (prompts.memory_label reads memory["dated"])
  earlier               a request naming a past period ("in May", "a maggio 2026", "last month", "nel 2025") gets,
                        for each recalled memory whose text was different then, that earlier text with its period
A request naming no past period, and a memory with no limit and a recent as-of, reach the model exactly as before.
Deterministic: dates by code (date_words, plan_dates), no model. Loaded only when a memory is written or recalled.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

AS_OF_DAYS = 90                 # a fact stated longer ago than this is labelled "as of <day>"
MAX_EARLIER = 2                 # earlier texts of one memory shown for a period
MAX_EARLIER_CHARS = 400
UNTIL_WINDOW = 40               # characters after "until" where its date must start
UNTIL = re.compile(
    r"(?<![\w'])(?:valid until|valid through|until|till|through|up to|fino (?:al|alla|allo|all'|ai|a)|"
    r"sino (?:al|a)|bis(?: zum| zur| ende)?|jusqu'(?:au|à la|à|a)|hasta(?: el| finales de)?)\s*", re.IGNORECASE)
END_OF = re.compile(r"(?:the )?end of |(?:la )?fine (?:di )?|ende |la fin |finales de ", re.IGNORECASE)
_LAST = r"(?:last|scors[oa]|dernière?|letzte[nrs]?|pasad[oa])"
LAST_MONTH = re.compile(rf"(?<!\w)(?:{_LAST} month|(?:il )?mese {_LAST}|le mois {_LAST}|{_LAST} Monat|el mes {_LAST})"
                        r"(?!\w)", re.IGNORECASE)
LAST_YEAR = re.compile(rf"(?<!\w)(?:{_LAST} year|(?:l')?anno {_LAST}|l'année {_LAST}|{_LAST}s? Jahr|el año {_LAST})"
                       r"(?!\w)", re.IGNORECASE)
_IN = r"(?:in|during|back in|a|ad|nel|nel mese di|durante|en|im|au mois de|en el mes de)"
IN_YEAR = re.compile(rf"(?<!\w){_IN}\s+(20\d\d)(?!\d)", re.IGNORECASE)


def _month_names() -> dict[str, int]:
    from engine.memory.date_words import _MONTHS

    return {name: number + 1 for names in _MONTHS.values() for number, name in enumerate(names)}


def _month_pattern() -> re.Pattern:
    words = "|".join(sorted(_month_names(), key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{_IN}\s+(?P<a>{words})(?:\s+(?P<ya>20\d\d))?|(?P<b>{words})\s+(?P<yb>20\d\d))(?!\w)",
                      re.IGNORECASE)


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _month_end(day: date) -> date:
    return date(day.year + day.month // 12, day.month % 12 + 1, 1) - timedelta(days=1)


# --------------------------------------------------------------------------- writing: as of, until


def until_of(text: str, anchor: date) -> str | None:
    """The ISO day a text says its fact holds until (on or after anchor, the day it was written); None: no limit."""
    from engine.memory.date_words import written_dates
    from engine.memory.plan_dates import months

    for match in UNTIL.finditer(text or ""):
        tail = text[match.end():match.end() + UNTIL_WINDOW]
        end_of = END_OF.match(tail)
        tail = tail[end_of.end():] if end_of else tail
        days = [when for when, where in written_dates(tail, anchor) if where <= 4]
        if days and not end_of:
            when = days[0]
        else:
            found = [when for when, where in months(tail, anchor) if where <= 4]
            if not found:
                continue
            when = _month_end(found[0])
        if when >= anchor:
            return when.isoformat()
    return None


def stamp(description: str, content: str, today: date | None = None) -> tuple[str, str | None]:
    """(as_of, valid_until) of a fact stated today."""
    today = today or date.today()
    return today.isoformat(), until_of(f"{description or ''}\n{content or ''}", today)


def expired(memory: Any, today: date | None = None) -> bool:
    """Its stated limit is past (a memory without one never expires)."""
    keys = memory.keys() if hasattr(memory, "keys") else ()
    until = _day(memory["valid_until"]) if "valid_until" in keys else None
    return until is not None and until < (today or date.today())


def label(memory: dict, today: date) -> str:
    """The date part of the memory's label when it differs from "saved <day>" ("" = as before)."""
    as_of, until = _day(memory.get("as_of")), _day(memory.get("valid_until"))
    if as_of is not None and (today - as_of).days > AS_OF_DAYS:
        saved = f"as of {as_of.isoformat()}"
    elif until is not None:
        saved = f"saved {str(memory.get('updated_at') or memory.get('created_at') or '')[:10]}"
    else:
        return ""
    return saved + (f", holds until {until.isoformat()}" if until is not None else "")


# --------------------------------------------------------------------------- reading: a past period


def past_period(text: str, today: date) -> tuple[date, date, str] | None:
    """(first day, last day, words) of the past period a request names; None when it names none, or the period is
    not over yet (the memory as it is answers)."""
    text = (text or "").replace("’", "'")
    period = None
    if LAST_MONTH.search(text):
        last = today.replace(day=1) - timedelta(days=1)
        period = (last.replace(day=1), last)
    elif LAST_YEAR.search(text):
        period = (date(today.year - 1, 1, 1), date(today.year - 1, 12, 31))
    elif match := _month_pattern().search(text):
        number = _month_names()[(match.group("a") or match.group("b")).lower()]
        year = match.group("ya") or match.group("yb")
        year = int(year) if year else today.year - (number > today.month)
        period = (date(year, number, 1), _month_end(date(year, number, 1)))
    elif match := IN_YEAR.search(text):
        period = (date(int(match.group(1)), 1, 1), date(int(match.group(1)), 12, 31))
    if period is None or period[1] >= today:
        return None
    first, last = period
    if first.month == 1 and last.month == 12 and first.year == last.year:
        words = str(first.year)
    else:
        from engine.memory.date_words import _MONTHS

        words = f"{_MONTHS['en'][first.month - 1].title()} {first.year}"
    return first, last, words


def earlier_texts(database: Any, memories: list[dict], first: date, last: date,
                  user_id: str | None) -> dict[str, list[tuple[str, str | None]]]:
    """memory id -> the texts (content, as_of) its versions held during the period that differ from its text now,
    newest first. A version holds from its own day to the day of the next one."""
    ids = [m["id"] for m in memories if m.get("id")]
    if not ids:
        return {}
    rows = database.query(
        f"SELECT memory_id, action, content, as_of, created_at FROM memory_versions WHERE user_id IS ? "
        f"AND memory_id IN ({', '.join('?' for _ in ids)}) ORDER BY memory_id, version", (user_id, *ids))
    by_memory: dict[str, list] = {}
    for row in rows:
        if row["action"] not in ("deleted", "forgotten"):
            by_memory.setdefault(row["memory_id"], []).append(row)
    current = {m["id"]: str(m.get("content") or "").strip() for m in memories}
    found: dict[str, list[tuple[str, str | None]]] = {}
    for memory_id, versions in by_memory.items():
        texts: list[tuple[str, str | None]] = []
        for i, row in enumerate(versions):
            start = _day(row["created_at"])
            end = _day(versions[i + 1]["created_at"]) if i + 1 < len(versions) else None
            if start is None or start > last or (end is not None and end <= first):
                continue
            content = str(row["content"] or "").strip()
            if content and content != current.get(memory_id) and content not in (t for t, _ in texts):
                texts.append((content, row["as_of"]))
        if texts:
            found[memory_id] = texts[::-1][:MAX_EARLIER]
    return found


def _earlier_line(words: str, content: str, as_of: str | None) -> str:
    text = content if len(content) <= MAX_EARLIER_CHARS else content[:MAX_EARLIER_CHARS].rstrip() + "..."
    return f"(In {words} this memory said{f', as of {as_of[:10]}' if as_of else ''}: {text})"


def for_turn(long_term: Any, memories: list[dict], text: str, user_id: str | None, today: date) -> list[dict]:
    """The turn's memories with memory.dated_memory: expired ones out, old facts labelled, the earlier texts of a
    past period the request names added to their memory's content."""
    kept = [m for m in memories if not expired(m, today)]
    period = past_period(text, today)
    earlier = earlier_texts(long_term.database, kept, period[0], period[1], user_id) if period and kept else {}
    result = []
    for memory in kept:
        extra = {}
        if dated := label(memory, today):
            extra["dated"] = dated
        if memory.get("id") in earlier:
            lines = "\n".join(_earlier_line(period[2], content, as_of) for content, as_of in earlier[memory["id"]])
            extra["content"] = f"{str(memory.get('content') or '').rstrip()}\n{lines}"
        result.append({**memory, **extra} if extra else memory)
    return result


__all__ = ["AS_OF_DAYS", "earlier_texts", "expired", "for_turn", "label", "past_period", "stamp", "until_of"]
