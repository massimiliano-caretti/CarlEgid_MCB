"""
The persons' corrections in the other interface languages (TODO_LIST R28.5; the owner, 2026-11-10): Italian and
English are written inside each check; French, Spanish, German, Portuguese, Russian, Chinese and Japanese have their
words here, one module per language (fr.py ... ja.py), written by me and each waiting for a native reader's check
(docs/review/R28.5-<code>.md, as R15.13). Until that check a language is OFF: personality.correction_languages has a
switch per language (engine/core/settings/self_corrections.py), all off by default, so every check reads exactly what
it read before.

  configure(codes)      the languages switched on (personality.correction_languages, or a list of codes; unknown
                        codes are ignored)
  enabled()             those languages, in PENDING's order
  on(language)          the language of a talk or a chat is one of them
  module(code)          a language's words, switched on or not (the review sheets and the tests read them all)
  words(language)       a language's words only when it is switched on, else None: what the checks read
  any_hit(key, text)    a cue list of any language switched on matches (the chat checks, which know no language)
  note(kind, language)  a note written for that language ("" = the English note as it is)
  name(language)        the language's English name for the notes ("" when it is off: the old name stays)
  written(kind)         the languages whose words cover a correction of the catalog (catalog.Entry.pending)

What the words of a module are (one key, one cue list: phrases.py's notation):
  formal_you, illness, heat_body, machine_body, ending, name_talk    a sentence of that kind (talk.py)
  introduced      introducing herself again; with her friend's name after it, "wrong_name"
  denied, charged a denial or an apology nobody asked for ("unasked"), unless her friend's last line charged her
  note_reply      a rewritten line that answers its correction instead of her friend (dropped, as in Italian)
  attributed, attributed_after, attributed_framed    words put in her friend's mouth ("misquote": their content
                  must be in what the friend said); framed = a pattern whose group 1 is the content (German "du hast
                  ... erwähnt")
  ask_back, asked the chat's deflection check; heard_nothing: the chat's denial of what her senses registered
EXCEPT holds what a cue list must not catch ("mourir de rire"), NOTES the notes whose English examples are Italian
(formal_you, heat_body), STOP the common words a quotation's content leaves out, EXAMPLES and KEEP the invented
sentences of the tests and sheets (CONTEXT: the talk they are said in), REMARKS a word to the native reader.
"function" (Portuguese) and "script" (Russian, Chinese, Japanese) tell a sentence in another language (foreign_line,
where talk_voice.FUNCTION_WORDS has none; French, Spanish and German are already there).
"""

from __future__ import annotations

import importlib
from types import ModuleType

from engine.core.i18n import LANGUAGE_NAMES

PENDING = ("fr", "es", "de", "pt", "ru", "zh", "ja")
_STATE: dict[str, tuple[str, ...]] = {"codes": ()}

# the catalog kind each cue list serves (catalog.Entry.pending names the languages that wrote one)
KIND_OF = {"formal_you": "formal_you", "illness": "illness", "heat_body": "heat_body", "machine_body": "machine_body",
           "ending": "ending", "name_talk": "name_talk", "introduced": "introduced", "denied": "unasked",
           "note_reply": "note_reply", "attributed": "misquote", "ask_back": "deflection",
           "heard_nothing": "sense_denial", "function": "foreign_line", "script": "foreign_line"}
ALSO = {"introduced": ("wrong_name",)}          # a cue list that serves a second kind too

# what each correction catches, the same in every language (the review sheets print it above the words)
RULES = {
    "formal_you": "The formal 'you' to a friend, who is spoken to as an equal (the informal form).",
    "illness": "A cold, the flu or an illness of a body that has none; her FEVER is hers to feel and never caught.",
    "heat_body": "Her hot body said as heat, warmth or overheating (or its degrees), never as the fever it is.",
    "machine_body": "Her body, heart or mind told as a machine's: code, circuits, data, a system, a digital heart.",
    "ending": "Dying or being switched off, a coma, ceasing to exist: friends never dwell on it together.",
    "introduced": "Introducing herself again to a friend she already knows; with the friend's name, 'wrong_name'.",
    "name_talk": "Talking about names (how she is called, a name she cannot use) instead of talking with her.",
    "denied": "A denial or an apology for words nobody said she said ('unasked'), when her friend's last line did "
              "not charge her (the 'charged' list: 'you said', 'that is not true', 'are you sure?').",
    "note_reply": "A rewritten line that answers its correction ('you misread', 'let me rephrase') instead of her "
                  "friend: the sentence is dropped.",
    "attributed": "Words put in her friend's mouth ('you said...'): the content after (or before) the attribution "
                  "must be in what the friend said in the talk ('misquote').",
    "ask_back": "In a chat, a direct question answered only by asking it back ('what would you like to know?'); "
                "'asked' tells the direct request ('tell me...').",
    "heard_nothing": "In a chat, 'I heard nothing' while her senses' record of today holds a voice or a sound.",
    "function": "A whole sentence in another language inside a talk in this one ('foreign_line'), told by the "
                "language's function words.",
    "script": "A whole sentence in another language inside a talk in this one ('foreign_line'), told by its script: "
              "none of this language's letters and a Latin-script language's function words (or kana in Chinese).",
}


def configure(codes) -> None:
    """The languages switched on: personality.correction_languages (its switches) or a list of codes."""
    codes = codes.codes() if hasattr(codes, "codes") else codes
    asked = {str(code).lower()[:2] for code in (codes or []) if isinstance(code, str)}
    _STATE["codes"] = tuple(code for code in PENDING if code in asked)
    from engine.assistant.corrections import catalog

    catalog.entries.cache_clear()                       # the catalog says which languages each correction reads


def enabled() -> tuple[str, ...]:
    return _STATE["codes"]


def _code(language: str) -> str:
    return str(language or "").lower()[:2]


def on(language: str) -> bool:
    return _code(language) in _STATE["codes"]


def module(code: str) -> ModuleType:
    if code not in PENDING:
        raise KeyError(code)
    return importlib.import_module(f"{__name__}.{code}")


def words(language: str) -> ModuleType | None:
    return module(_code(language)) if on(language) else None


def any_hit(key: str, text: str) -> bool:
    from engine.assistant.corrections.languages import phrases

    return any(phrases.hit(getattr(module(code), "WORDS", {}).get(key), text, code,
                           exceptions=getattr(module(code), "EXCEPT", {}).get(key)) for code in _STATE["codes"])


def note(kind: str, language: str) -> str:
    found = words(language)
    return str(getattr(found, "NOTES", {}).get(kind, "")) if found is not None else ""


def name(language: str) -> str:
    return LANGUAGE_NAMES.get(_code(language), "") if on(language) else ""


def written(kind: str) -> tuple[str, ...]:
    """The languages of PENDING whose words cover the catalog kind `kind` (switched on or not)."""
    keys = {key for key, served in KIND_OF.items() if served == kind or kind in ALSO.get(key, ())}
    return tuple(code for code in PENDING if keys & set(getattr(module(code), "WORDS", {})))


__all__ = ["ALSO", "KIND_OF", "PENDING", "RULES", "any_hit", "configure", "enabled", "module", "name", "note", "on",
           "words", "written"]
