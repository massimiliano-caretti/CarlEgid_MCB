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


@lru_cache(maxsize=32)
def _catalog(code: str) -> dict[str, str]:
    try:
        data = json.loads((CATALOG_DIR / f"{code}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_catalogs() -> int:
    """Every catalog read into the cache (the start-up's turn-path warm-up, engine/app/turn_warm_up.py: about 700 KB
    each, they were read on the event loop by the first answer's cue phrases); returns how many are loaded."""
    return sum(bool(_catalog(code)) for code in catalog_codes())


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
    for text in (template, *(_catalog(code).get(template, "") for code in catalog_codes())):
        for phrase in str(text or "").split("|"):
            phrase = " ".join(phrase.replace("’", "'").lower().split())
            if phrase and phrase not in found:
                found.append(phrase)
    return tuple(found)
