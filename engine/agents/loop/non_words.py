"""
Words that are no Italian words in an Italian answer (agent.answer_words_check).

Live 2026-10-27/30 (chat 00000000, lfm2.5:8b): "provisco", "abbastata", "puranto", "aneddi": a small model writing
sounds. "curvo" (10479: "sveglia e curvo") is a word in the wrong place: this check does not see it, by design.

found(text, request): lower-case words of MIN_LETTERS or more, outside code, links and quotes, of an Italian answer
(language_check's own words), that the machine's Italian Hunspell dictionary does not know (italian_words.py), that
the person did not write and that no COMPOUND prefix explains ("fotorealistica", "bioinformatico"). Spellings Italian
never has (FOREIGN: k, w, x, y, j) are taken for a foreign term. With no dictionary on the machine: nothing happens.
At most one rewrite naming the words, never a replacement by code. Measured 2026-10-31 over the 200 final answers of
that chat since 10-17: 21 hits in no-tool answers, 19 true by hand (false: "venturine", a rare word; "taggare", a
neologism). A turn with a tool is checked too (live 2026-11-17 18:51: "preferisci che continuamo a lavorare" after
show_expression went out unread): the names and results of its tools count as the person's words, and a word ending
in a consonant is a technical term there ("matplotlib", "dataset": 19 of the 56 tool turns hit on her 1305 answers to
2026-11-17 by such terms alone). With it 37 tool turns hit, 30 true by hand ("continuamo", "grafiica", "verficati",
"arrivaranno"; false: "renderato" 3, "luccese", "taggare", "sonificazione", "convoluzioni"). "annoyo" is lost to FOREIGN.

Two holes of 22 November 2026: a non-word in quotes ("chi è stato \"adoatto\"", their talk at 10:46) and one opening
a sentence ("Volei generare un video", the owner's chat at 20:30): quotes were left out as titles and a capital as a
name. In a talk, a quote of one or two lower-case words is a scare quote, never a title (SCARE: on their 2527 talk lines 10 such
words unknown and unwritten before, 7 true: "densezza", "premurci", "levigiamo"; false "umami", "mantile",
"nascostasi"); a sentence's first word is checked lower-cased when it is plain Italian in its letters and ends in a
vowel and is no vocative (FIRST: 9 non-words of 22 capitalised unknown first words; the names "Liestal", "Gundam",
"Marrakech", "Pétion" end in a consonant or hold letters or accents Italian has not, "Amuro" was written before).
"""

from __future__ import annotations

import re
from typing import Any

MIN_LETTERS = 6
MAX_NAMED = 4
SHOWN = re.compile(r"```.*?(?:```|$)|`[^`\n]*`|https?://\S+|\[[^\]]*\]\([^)]*\)|\"[^\"\n]*\"|“[^”\n]*”|«[^»\n]*»|"
                   r"\*[^*\n]+\*", re.DOTALL)
TOKEN = re.compile(r"(?<![\w`/_.'’-])[a-zà-ÿ]{%d,}(?![\w`/_'’-])" % MIN_LETTERS)
# a word after an Italian elision ("giocare d'antipiede", their talk of 17 November): TOKEN skips every word after an
# apostrophe (a contraction, a code name), so the elided article or preposition is matched first
ELIDED = r"(?<![\w`/_.'’-])(?i:l|d|un|dell|dall|nell|sull|all|coll|quell|quest|bell|sant|nessun|ch|c|s|m|t|v|n)['’]"
SCARE = re.compile(r"[\"“«]\s*([a-zà-ù'’]{3,}(?:\s+[a-zà-ù'’]{3,})?)\s*[\"”»]")
FIRST = re.compile(r"(?:^|(?<=[.!?]\s)|(?<=\n))[\s*_]*([A-ZÀÈÉÌÒÙ][a-zàèéìòù]{3,}[aeiouàèéìòù])(?![\w'’])(?!\s*[,!:])")   # never a vocative ("Marco,")
FOREIGN = re.compile(r"[kwxyj]")
TERM_END = re.compile(r"[^aeiouàèéìòù]$")      # Italian words end in a vowel: "reportlab", "frontend" are terms
# "ri" explains only a long rest: "riacquisisco" is a word, "riposso" (live 2026-11-17, for "riposi") and "rilenta"
# are not -- a short real ri- word ("rifare") is in the dictionary anyway (measured on her 1897 saved answers: those 2)
COMPOUND = re.compile(r"^(?:(?:auto|bio|foto|geo|iper|macro|meta|micro|multi|neuro|post|pre|super|tele)(?=.{4})|"
                      r"ri(?=.{7}))")
NOTE = ("[System note] These are not Italian words: {words}. Write the same answer again with correct Italian words "
        "(say it more simply if you are unsure of a word).")


def found(text: str, request: str = "", min_letters: int = MIN_LETTERS, terms: bool = False,
          quoted: bool = False) -> list[str]:
    """The non-words of an Italian answer, in order ([] when it is not Italian or there is no dictionary); a talk
    between two persons checks shorter words too (min_letters 4: "la goma", 7 of 8 real misspellings in their talks);
    `terms` (a turn with tools): a word ending in a consonant is a technical term ("matplotlib", "ffmpeg", "dataset");
    `quoted` (a talk line): the scare quotes' words are checked too (a chat may quote a word to speak of it)."""
    from engine.agents.loop.language_check import CLEAR, _scores
    from engine.assistant.style.italian_words import available, known

    plain = SHOWN.sub(" ", str(text or ""))
    if not available() or _scores(plain).get("it", 0) < CLEAR:
        return []
    his = set(re.findall(r"[a-zà-ÿ]+", str(request or "").lower()))
    words: dict[str, None] = {}
    token = TOKEN if min_letters == MIN_LETTERS else re.compile(TOKEN.pattern.replace(f"{{{MIN_LETTERS},}}",
                                                                                         f"{{{min_letters},}}"))
    elided = re.compile(ELIDED + rf"([a-zà-ÿ]{{{min_letters},}})(?![\w`/_'’-])")
    scare = " ".join(SCARE.findall(re.sub(r"```.*?(?:```|$)|`[^`\n]*`", " ", str(text or ""), flags=re.DOTALL)))
    for word in token.findall(plain) + elided.findall(plain) + token.findall(scare if quoted else "") + \
            _first_words(plain, request):
        if word in his or FOREIGN.search(word) or (terms and TERM_END.search(word)) or known(word):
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
