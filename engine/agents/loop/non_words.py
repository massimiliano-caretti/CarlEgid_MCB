"""
Words that are no Italian words in an Italian answer (agent.answer_words_check).

"tavolire", "finestrume": a small model writing sounds. A real word in the wrong place
is not seen by this check, by design.

found(text, request): lower-case words of MIN_LETTERS or more, outside code, links and quotes, of an Italian answer
(language_check's own words), that the machine's Italian Hunspell dictionary does not know (italian_words.py), that
the person did not write and that no COMPOUND prefix explains ("fotorealistica", "bioinformatico"). Spellings Italian
never has (FOREIGN: k, w, x, y, j) are taken for a foreign term. With no dictionary on the machine: nothing happens.
At most one rewrite naming the words, never a replacement by code. The false hits seen are rare
words ("venturine") and neologisms ("taggare"). A turn with a tool is checked too: the names and results of its tools
count as the person's words, and a word ending in a consonant is a technical term there ("matplotlib", "dataset"). A
word with a foreign letter is lost to FOREIGN.

A non-word opening a sentence is found too, though a capital is mostly a name: a sentence's first word is checked
lower-cased when it is plain Italian in its letters and ends in a vowel and is no vocative (FIRST: most names
end in a consonant, hold letters or accents Italian has not, or were written before).
"""

from __future__ import annotations

import re
from typing import Any

MIN_LETTERS = 6
MAX_NAMED = 4
SHOWN = re.compile(r"```.*?(?:```|$)|`[^`\n]*`|https?://\S+|\[[^\]]*\]\([^)]*\)|\"[^\"\n]*\"|“[^”\n]*”|«[^»\n]*»|"
                   r"\*[^*\n]+\*", re.DOTALL)
TOKEN = re.compile(r"(?<![\w`/_.'’-])[a-zà-ÿ]{%d,}(?![\w`/_'’-])" % MIN_LETTERS)
# a word after an Italian elision ("un'aranccia"): TOKEN skips every word after an
# apostrophe (a contraction, a code name), so the elided article or preposition is matched first
ELIDED = re.compile(r"(?<![\w`/_.'’-])(?i:l|d|un|dell|dall|nell|sull|all|coll|quell|quest|bell|sant|nessun|"
                    r"ch|c|s|m|t|v|n)['’]"
                    r"([a-zà-ÿ]{%d,})(?![\w`/_'’-])" % MIN_LETTERS)
FIRST = re.compile(r"(?:^|(?<=[.!?]\s)|(?<=\n))[\s*_]*([A-ZÀÈÉÌÒÙ][a-zàèéìòù]{3,}[aeiouàèéìòù])(?![\w'’])(?!\s*[,!:])")   # never a vocative ("Marco,")
FOREIGN = re.compile(r"[kwxyj]")
TERM_END = re.compile(r"[^aeiouàèéìòù]$")      # Italian words end in a vowel: "reportlab", "frontend" are terms
# "ri" explains only a long rest: "riacquisisco" is a word, "rivento" is not -- a short
# real ri- word ("rifare") is in the dictionary anyway
COMPOUND = re.compile(r"^(?:(?:auto|bio|foto|geo|iper|macro|meta|micro|multi|neuro|post|pre|super|tele)(?=.{4})|"
                      r"ri(?=.{7}))")
NOTE = ("[System note] These are not Italian words: {words}. Write the same answer again with correct Italian words "
        "(say it more simply if you are unsure of a word).")


def found(text: str, request: str = "", terms: bool = False) -> list[str]:
    """The non-words of an Italian answer, in order ([] when it is not Italian or there is no dictionary);
    `terms` (a turn with tools): a word ending in a consonant is a technical term ("matplotlib", "ffmpeg", "dataset")."""
    from engine.agents.loop.language_check import CLEAR, _scores
    from engine.assistant.style.italian_words import available, known

    plain = SHOWN.sub(" ", str(text or ""))
    if not available() or _scores(plain).get("it", 0) < CLEAR:
        return []
    written = set(re.findall(r"[a-zà-ÿ]+", str(request or "").lower()))
    words: dict[str, None] = {}
    for word in TOKEN.findall(plain) + ELIDED.findall(plain) + _first_words(plain, request):
        if word in written or FOREIGN.search(word) or (terms and TERM_END.search(word)) or known(word):
            continue
        rest = COMPOUND.sub("", word)
        if rest == word or not known(rest):
            words[word] = None
    return list(words)


def _first_words(plain: str, request: str) -> list[str]:
    """The first words of the sentences, lower-cased, that are no name: no name of a person here, never written with
    its capital elsewhere in the text or the request (FIRST: Italian letters only, a vowel at the end)."""
    from engine.core import persons

    found = [word for word in FIRST.findall(plain) if word not in persons.known_names()]
    elsewhere = f"{FIRST.sub(' ', plain)}\n{request or ''}"
    return [word.lower() for word in found if not re.search(rf"(?<!\w){re.escape(word)}(?!\w)", elsewhere)]


def tool_words(loop: Any) -> list[str]:
    """The texts of this turn's tools: their names and results (the names and terms an answer may take from them)."""
    return [str(entry[0]) for entry in getattr(loop, "tool_log", []) or [] if entry] + \
        [str(item) for item in getattr(loop, "tool_outputs", []) or []] + \
        [str(item) for item in getattr(loop, "successful_scripts", []) or []]     # run_python's code


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies
    from engine.agents.loop.harness_announced import request_of

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "answer_words_check", False) or not applies(loop):
        return ""
    tools = tool_words(loop)
    words = found(text, " ".join([request_of(loop), *tools]), terms=bool(tools))
    return NOTE.format(words=", ".join(f'"{word}"' for word in words[:MAX_NAMED])) if words else ""


__all__ = ["NOTE", "found", "note", "tool_words"]
