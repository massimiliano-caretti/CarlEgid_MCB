"""
Dated plans in the long-term memory (memory.plan_dates): a plan keeps its dates and is never the present before it
starts.

Live 2026-11-24, the owner's chat: the assistant asked "what do you have planned today at <a university>?" and how
his work "in <a city>" was going. His memories held that stay as a plan, three months a few months away, but one
memory said "The user conducts research at <the university>": a plan stored as a present fact, written from the
ASSISTANT's question of 17/11 (he had not named the place in that message), and the memory index showed only the
descriptions, none of which carried the dates. A second memory of the plan kept its topic but not its dates in the
description.

  PLAN_RULE              the extraction prompt's rule: every date or period the user gave stays in the description
                         and the content, a plan is written as a plan, only the user's own words become facts
  INDEX_RULE             the memory index's rule: a plan not begun is never the present, and what the person works
                         on, studies or plans comes only from the memories and their words, never two joined into one
  months(text, anchor)   month names with no day ("a marzo", "in March 2027"): the first of that month, on or after
                         the anchor's month (an ambiguous word -- "may", "mai", "march" -- only with a year)
  dates_of(text, anchor) (date, is_month) of every written date and month of a text
  plan_span(memory)      (first, last, months only) of the dates a project memory writes after the day it was
                         written: a plan
  plan_label(memory, today)  "a plan, Mar 2027 to 30 May 2027: not begun yet" ("" for no plan): in the index line
                         and in the memories section, so the plan's dates and state are read with it
  dropped(item, user_text, today)  the future dates of the user's message that an extracted item lost: a clause of
                         the message holding a date after today shares two words (or one name) with an item that
                         writes no date; restore(item, dates, today) writes them back, in description and content
  names_from_answer(item, user_text, assistant_text)  why an item is the assistant's words, not the user's: names it
                         holds (capitalised, four letters or more) that only the assistant's text says, a name it
                         calls the person by aside ("" otherwise; a short reply of the user, a confirmation, keeps the
                         rule out)
  SUPERSEDED             the mark of a memory a plan made wrong (engine/maintenance/plan_memories.py): such a memory is
                         left out of the index and of the memories section; nothing is deleted

Pure text, no model. Italian, English, French, German and Spanish month names (date_words).
"""

from __future__ import annotations

import re
from datetime import date

from engine.memory.date_words import _MONTHS, said_dates, written_dates

SUPERSEDED = "[superseded]"
PLAN_RULE = ("\nA plan or anything still to come keeps EVERY date or period the user gave, as absolute dates (\"from "
             "1 March 2027 to 30 May 2027\", \"March 2027\"), in BOTH the description and the content, and is written as "
             "a plan (\"will go\", \"plans to\"), never as what the user does now. Only what the USER said is a fact: "
             "the assistant's questions, guesses or offers are never facts about the user.")
INDEX_RULE = ("(A memory marked \"a plan ... not begun yet\" is still to come: never ask or speak of it as what the "
              "person does today or now. What the person works on, studies or plans comes only from these memories "
              "and their own words, each as it is written: never join two memories into one claim -- the topic of a "
              "plan is not the topic of their thesis or job.)")
AMBIGUOUS = {"may", "mai", "march", "mars"}
_MONTH_INDEX = {name: number + 1 for names in _MONTHS.values() for number, name in enumerate(names)}
MONTH_ONLY = re.compile(rf"(?<![\d\w])(?<!\d )(?P<month>{'|'.join(sorted(_MONTH_INDEX, key=len, reverse=True))})"
                        r"(?![\w])(?:,?\s+(?P<year>20\d\d)\b)?(?!\s*\d)", re.IGNORECASE)
YEAR = re.compile(r"(?<![\d/-])20\d\d(?![\d/-])")
CLAUSE = re.compile(r"[.;:!?\n]+|\s+(?:mentre|ma|però|poi|invece|while|but|whereas|then)\s+", re.IGNORECASE)
WORD = re.compile(r"[^\W\d_]{4,}", re.UNICODE)
NAME = re.compile(r"(?<![.!?]\s)(?<!^)(?<!\n)(?<!\n- )\b[A-ZÀ-Ý][^\W\d_]{3,}")
STOP = {"user", "utente", "the", "that", "this", "with", "from", "will", "sarà", "della", "delle", "dello", "nella",
        "alla", "sono", "anche", "come", "dove", "quando", "how", "apply"}
STEM = 5
SHORT_REPLY_WORDS = 8
# a name said to the person ("Max, ...", "..., Max!"): how the assistant addresses them, never a fact it gave
VOCATIVE = re.compile(r"(?:^|(?<=[.!?\n])\s*|,\s*)[A-ZÀ-Ý][^\W\d_]{3,}(?=\s*[,!?.])")
SHORT_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def months(text: str, anchor: date) -> list[tuple[date, int]]:
    """(the first of the month, where it is written) of every month named with no day."""
    found = []
    for match in MONTH_ONLY.finditer(text or ""):
        word, year = match.group("month").lower(), match.group("year")
        if word in AMBIGUOUS and not year:
            continue
        number = _MONTH_INDEX[word]
        when = date(int(year), number, 1) if year else date(anchor.year + (number < anchor.month), number, 1)
        found.append((when, match.start()))
    return found


def dates_of(text: str, anchor: date) -> list[tuple[date, bool]]:
    """(date, is a whole month) of the dates and the months a text writes."""
    return [(when, False) for when, _ in written_dates(text, anchor)] + [(when, True) for when, _ in months(text, anchor)]


def _anchor(memory: dict) -> date:
    from engine.memory.turn_recall import written_anchor
    return written_anchor(memory)


def plan_span(memory: dict) -> tuple[date, date, bool] | None:
    """(first, last, only months) of the dates a project memory writes after the day it was written; None: no plan (a
    memory about the user, a birthday with no year, is no plan)."""
    if memory.get("type") != "project":
        return None
    anchor = _anchor(memory)
    dates = [(when, month) for when, month in dates_of(f"{memory.get('description') or ''}\n{memory.get('content') or ''}",
                                                       anchor) if when > anchor]
    if not dates:
        return None
    first, last = min(dates), max(dates)
    return first[0], last[0], first[1] and last[1]


def _day(when: date, month: bool) -> str:
    return f"{SHORT_MONTHS[when.month - 1]} {when.year}" if month else f"{when.day} {SHORT_MONTHS[when.month - 1]} {when.year}"


def plan_label(memory: dict, today: date) -> str:
    """"a plan, <first>[ to <last>]: not begun yet | in progress | over" ("" when the memory dates no plan)."""
    span = plan_span(memory)
    if span is None:
        return ""
    first, last, _ = span
    anchor_month = dates_of(f"{memory.get('description') or ''}\n{memory.get('content') or ''}", _anchor(memory))
    month_of = {when: month for when, month in anchor_month}
    period = _day(first, month_of.get(first, False)) + ("" if last == first else f" to {_day(last, month_of.get(last, False))}")
    end = date(last.year + last.month // 12, last.month % 12 + 1, 1) if month_of.get(last, False) else last
    state = "not begun yet" if today < first else "over" if today > end else "in progress"
    return f"a plan, {period}: {state}"


def superseded(memory: dict) -> bool:
    return str(memory.get("description") or "").startswith(SUPERSEDED)


def _stems(text: str) -> set[str]:
    return {word.lower()[:STEM] for word in WORD.findall(text or "") if word.lower() not in STOP}


def names(text: str) -> set[str]:
    return {word.lower()[:STEM] for word in NAME.findall(text or "") if word.lower() not in STOP}


def _item_text(item: dict) -> str:
    return f"{item.get('description') or ''}\n{item.get('content') or ''}"


def dropped(item: dict, user_text: str, today: date) -> list[date]:
    """The future dates of the user's message an item lost (see the module docstring); [] when it keeps its own."""
    text = _item_text(item)
    if str(item.get("type") or "").lower() not in ("project", "user") or dates_of(text, today) or YEAR.search(text):
        return []
    stems, named = _stems(text), names(text)
    lost: list[date] = []
    for clause in CLAUSE.split(user_text or ""):
        future = [when for when, _ in dates_of(clause, today) if when > today]
        future += [when for when in said_dates(clause, today)[1] if when > today]
        shared = _stems(clause) & stems
        if future and (len(shared) >= 2 or shared & named):
            lost += [when for when in future if when not in lost]
    return sorted(lost)


def restore(item: dict, lost: list[date], user_text: str, today: date) -> dict:
    """The item with the dates it lost written in its description and content (a month said alone: the month)."""
    said = {when: month for clause in CLAUSE.split(user_text or "") for when, month in dates_of(clause, today)}
    words = [_day(when, said.get(when, False)) for when in lost]
    when = words[0] if len(words) == 1 else f"{words[0]} to {words[-1]}"
    return {**item, "description": f"{str(item.get('description') or '').rstrip(' .')} ({when})",
            "content": f"{str(item.get('content') or '').rstrip()} When: {when} (said on {today.isoformat()})."}


def names_from_answer(item: dict, user_text: str, assistant_text: str) -> str:
    """Why the item is the assistant's words and not a fact the user gave ("" when it may be one)."""
    if str(item.get("type") or "").lower() not in ("project", "user") or len((user_text or "").split()) <= SHORT_REPLY_WORDS:
        return ""
    named = names(_item_text(item))
    if not named:
        return ""
    user, answer = _stems(user_text), _stems(VOCATIVE.sub(" ", assistant_text or ""))
    if named & user or not named <= answer:
        return ""
    return "names only the assistant said, not the user"


__all__ = ["SUPERSEDED", "PLAN_RULE", "INDEX_RULE", "months", "dates_of", "names", "plan_span", "plan_label", "superseded",
           "dropped", "restore", "names_from_answer"]
