"""
Localizable user-facing messages.

The engine is written in English. Text that reaches the user (status lines,
HTTP error details, permission summaries, notifications) is created with msg():

    await context.status(msg("Reading page: {url}", url=url))
    raise HTTPException(status_code=409, detail=msg("Wait for the answer to finish"))

msg() returns a normal string (the formatted English text) that also remembers
its template and parameters. Stream events and HTTP errors forward them to the
interface, which looks the template up in the catalog of the selected language
(interface/i18n/<code>.json) and falls back to the English text.
Text meant for the model (tool results, prompts) is plain English and is not translated.
"""

from __future__ import annotations

import json
from functools import lru_cache
from json.decoder import scanstring
from pathlib import Path
from typing import Any


class Localizable(str):
    """Formatted English text carrying the template and parameters needed to translate it."""

    key: str
    params: dict[str, Any]


def msg(template: str, **params: Any) -> Localizable:
    text = Localizable(template.format(**params) if params else template)
    text.key = template
    text.params = {name: (value if isinstance(value, (int, float, bool)) else str(value)) for name, value in params.items()}
    return text


def localization_fields(text: Any, prefix: str = "") -> dict[str, Any]:
    """Extra event/response fields for a localizable text ({} for plain strings)."""
    if isinstance(text, Localizable):
        return {f"{prefix}key": text.key, f"{prefix}params": text.params}
    return {}


def mark(text: str) -> str:
    """
    Marks a constant string as translatable without changing it (the interface translates it
    when it shows it). The catalog extractor (scripts/i18n/extract_i18n.py) collects marked strings.
    """
    return text


CATALOG_DIR = Path(__file__).resolve().parents[2] / "interface" / "i18n"

# The English name of every interface language (interface/js/i18n/index.js) and of the ones planned next (TODO_LIST
# LANG-1), for the lines that tell a model which language to write in: the one map, read by the prompts, the
# delegation brief, the person's talks, accommodation, the gallery and the stray-message check
LANGUAGE_NAMES = {"en": "English", "it": "Italian", "fr": "French", "es": "Spanish", "de": "German", "pt": "Portuguese",
                  "nl": "Dutch", "ru": "Russian", "zh": "Chinese", "ja": "Japanese", "ko": "Korean", "pl": "Polish",
                  "sv": "Swedish", "el": "Greek", "ro": "Romanian", "cs": "Czech", "hu": "Hungarian", "uk": "Ukrainian"}


def catalog_codes() -> tuple[str, ...]:
    """The languages with a start-up catalog on disk (interface/i18n/<code>.json; English is the source and has none):
    the engine's one list of the interface languages, following interface/js/i18n/index.js through the catalogs."""
    return tuple(sorted(path.stem for path in CATALOG_DIR.glob("*.json") if path.stem != "keys"))


def _read(code: str) -> dict[str, str]:
    """A start-up catalog as it is on disk ({} when missing or broken), read now and not kept."""
    try:
        data = json.loads((CATALOG_DIR / f"{code}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


@lru_cache(maxsize=32)
def _catalog(code: str) -> dict[str, str]:
    """A whole catalog, kept once read: for the texts shown in one language (localized())."""
    return _read(code)


@lru_cache(maxsize=64)
def _cues(code: str) -> dict[str, str]:
    """Only the cue lists of a catalog (its keys holding "|", about 140 of its 8 000 strings): what the readers of
    every language need on each turn (cue_phrases, presence/cue_words.py, self_claim_words.py), kept without the rest
    (LANG-1: 17 whole catalogs held about 29 MB), and found without parsing the whole file (see _cue_entries)."""
    try:
        text = (CATALOG_DIR / f"{code}.json").read_text(encoding="utf-8")
    except OSError:
        return {}
    found = _cue_entries(text)
    if found is None:                                 # not the flat {"text": "text"} shape: the whole parse decides
        found = {key: value for key, value in _read(code).items() if "|" in key}
    return found


def _escaped(text: str, at: int) -> bool:
    """The character at `at` follows an odd number of backslashes."""
    count = 0
    while at - count - 1 >= 0 and text[at - count - 1] == "\\":
        count += 1
    return count % 2 == 1


def _cue_entries(text: str) -> dict[str, str] | None:
    """
    The entries of a catalog's JSON text whose key holds "|", None when the text is not a flat object of strings.
    A "|" can only stand inside a JSON string, whose opening quote is the nearest unescaped quote before it: so each
    "|" leads to its string, a key when a ":" follows it (then its value is read), else a value (skipped). About 150
    strings of a catalog's 8 000 are visited, so 17 catalogs take a few milliseconds instead of a 130 ms parse
    (tests/unit/core/test_i18n_cues.py: the same entries as the whole parse, for every catalog).
    """
    found: dict[str, str] = {}
    at = text.find("|")
    while at != -1:
        start = text.rfind('"', 0, at)
        while start > 0 and _escaped(text, start):
            start = text.rfind('"', 0, start)
        try:
            string, end = scanstring(text, start + 1)
        except ValueError:
            return None
        if start < 0 or end <= at:
            return None
        colon = end
        while colon < len(text) and text[colon] in " \t\r\n":
            colon += 1
        if colon < len(text) and text[colon] == ":":     # a key: its value follows
            quote = colon + 1
            while quote < len(text) and text[quote] in " \t\r\n":
                quote += 1
            if quote >= len(text) or text[quote] != '"':
                return None
            try:
                value, end = scanstring(text, quote + 1)
            except ValueError:
                return None
            found[string] = value
        at = text.find("|", end)
    return found


def cue_list(code: str, key: str) -> str:
    """A catalog's translation of a cue list ("" when it lacks it); a list of one phrase (no "|") is looked up in the
    whole catalog."""
    return (_cues(code) if "|" in key else _catalog(code)).get(key, "")


def translations(key: str) -> tuple[str, ...]:
    """The translation of one key in every catalog (the missing ones left out), the catalogs read now and not kept:
    for a caller that matches one text in any language and keeps the result itself."""
    return tuple(text for text in (_read(code).get(key, "") for code in catalog_codes()) if text)


def translated_now(texts: list[Any], language: str) -> list[str]:
    """Several texts in one language, its catalog read now and not kept: for a caller that needs a few strings of
    every language once (the Telegram command menu), so the whole catalogs do not stay in memory."""
    catalog = _read(language) if language and language != "en" else {}
    found = []
    for text in texts:
        template = catalog.get(text.key) if isinstance(text, Localizable) else None
        try:
            found.append(template.format(**text.params) if template else str(text))
        except (KeyError, IndexError, ValueError):
            found.append(str(text))
    return found


def load_catalogs() -> int:
    """Every catalog's cue lists read into the cache (the start-up's turn-path warm-up, engine/app/turn_warm_up.py:
    the files are about 700 KB each, and the first answer's cue phrases read them all on the event loop); returns how
    many catalogs have them. The whole catalogs are read only when a text is shown in their language."""
    return sum(bool(_cues(code)) for code in catalog_codes())


def localized(text: Any, language: str | None) -> str:
    """
    The text in the given interface language, translated on the engine side with the interface's own catalog, for
    the few texts stored as they are (a question that closes a turn, the labels of answer buttons). Plain strings,
    English, unknown languages and untranslated templates stay as they are.
    """
    code = str(language or "").strip().lower().replace("_", "-").split("-")[0]
    if not isinstance(text, Localizable) or not code.isalpha() or code == "en":
        return str(text)
    template = _catalog(code).get(text.key)
    if not template:
        return str(text)
    try:
        return template.format(**text.params)
    except (KeyError, IndexError, ValueError):
        return str(text)


@lru_cache(maxsize=64)
def cue_phrases(template: str) -> tuple[str, ...]:
    """
    A list of cue phrases in every language CarlEgid speaks: `template` is the English list ("|" between the phrases,
    marked with mark() so that every catalog carries it) and each catalog's translation is that language's own list.
    Lower case, without duplicates, English first. For the rules that recognise a cue in the user's message (the
    engine itself, never shown); a catalog that lacks the key adds nothing.
    """
    found: list[str] = []
    for text in (template, *(cue_list(code, template) for code in catalog_codes())):
        for phrase in str(text or "").split("|"):
            phrase = " ".join(phrase.replace("’", "'").lower().split())
            if phrase and phrase not in found:
                found.append(phrase)
    return tuple(found)
