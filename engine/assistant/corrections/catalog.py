"""
Every correction in one list, gathered from where each one lives (no module moved: the list reads them), so the one
registry (registry.py) knows the rule behind each kind it counts.

    entries()        [Entry]: name (the registry's kind), languages (the words it reads), where (chat / line),
                     how (rewrite: the line is written again with a note; fix: changed in place, no model; drop: the
                     sentence goes),
                     rule (one line, the correction's own words), module, pending (the other languages whose words
                     are written for it and wait for a native reader's check: corrections/languages;
                     one switched on in agent.correction_languages joins `languages`)
    by_name(name)    the entry of a registry kind, None for an unknown one

Sources, read at call time: the chat answer gates (answer_gates.first: their module and reason) and the in-place fixes
of every line (FIXES).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class Entry:
    name: str
    where: str
    how: str
    rule: str
    module: str
    languages: tuple = ("it", "en")
    pending: tuple = ()


# the corrections whose words are Italian only (their notes are English, as every note): a user of another language
# gets the rest
ITALIAN_ONLY = {"formal_you", "foreign_word", "misforms", "article_forms", "greeting_of_the_hour",
                "weekday_of_the_calendar", "non_word", "non_words", "stray_english",
                "misused_word", "noun_gender", "bare_state", "fragment", "noun_noun", "grammar_slips",
                "verb_order", "stare_finite", "plural_you", "wrong_preposition", "broken_idiom", "confused_verb",
                "bare_participle", "stare_state", "noun_number", "lone_word", "third_you", "person_clash",
                "double_gerund", "mid_capitals", "adjective_number", "modal_bare", "tu_person",
                "together_number", "missing_reflexive", "subject_number",
                "adjective_gender"}


# In-place fixes of an answer (no model, no retry), each with the function that makes it
FIXES = (
    ("wish_of_the_hour", "line", "a goodbye wish of another part of the day becomes this hour's",
     "engine.assistant.style.day_words.wishes"),
    ("weekday_of_the_calendar", "line", "a weekday tied to today, tomorrow, yesterday or a date is the calendar's",
     "engine.assistant.style.day_words.weekdays"),
    ("greeting_of_the_hour", "line", "a greeting of another part of the day becomes this hour's",
     "engine.assistant.style.greetings.fix"),
    ("misforms", "line", "a form that does not exist becomes its one right form",
     "engine.assistant.style.misforms.fix"),
    ("article_forms", "line", "a masculine article that does not fit its word becomes its one right form",
     "engine.assistant.style.article_forms.fix"),
    ("mid_capitals", "line", "a word that is never a name, capitalised inside a sentence, is written lower case",
     "engine.assistant.style.mid_capitals.fix"),
    ("no_robot", "chat", "an answer never signs itself with a robot emoji",
     "engine.assistant.style.misforms.without_robot"),
)
GATE = re.compile(r"\((\w+)\.note,\s*\"([^\"]+)\"\)")


def _gates() -> list[Entry]:
    """The chat answer gates, read from answer_gates.first's own list (its source: one list, never a copy)."""
    from engine.agents.loop import answer_gates

    source = Path(answer_gates.__file__).read_text(encoding="utf-8")
    return [Entry(name, "chat", "rewrite", reason, f"engine.agents.loop.{name}")
            for name, reason in GATE.findall(source)]


@lru_cache(maxsize=1)
def entries() -> tuple[Entry, ...]:
    found: dict[str, Entry] = {}
    for entry in _gates():
        found.setdefault(entry.name, entry)
    for name, where, rule, function in FIXES:
        found.setdefault(name, Entry(name, where, "fix", rule, function))
    return tuple(_with_languages(Entry(**{**entry.__dict__, "languages": ("it",)}) if entry.name in ITALIAN_ONLY
                                 else entry) for entry in found.values())


def _with_languages(entry: Entry) -> Entry:
    """The other languages written for a correction (pending) and those of them switched on (read too)."""
    from engine.assistant.corrections import languages

    written = languages.written(entry.name)
    if not written:
        return entry
    read = tuple(code for code in written if code in languages.enabled())
    return Entry(**{**entry.__dict__, "languages": entry.languages + read, "pending": written})


def by_name(name: str) -> Entry | None:
    return next((entry for entry in entries() if entry.name == name), None)


__all__ = ["Entry", "FIXES", "ITALIAN_ONLY", "by_name", "entries"]
