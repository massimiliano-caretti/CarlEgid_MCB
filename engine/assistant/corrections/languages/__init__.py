"""
The answer checks in the other interface languages: Italian and English have their words in the checks themselves, each
other language adds its own (words.py) and stays OFF until a native reader has checked them: agent.correction_languages
lists the codes switched on ([] = Italian and English only, as before).

  configure(codes)    the languages switched on (an unknown code is ignored)
  any_hit(key, text)  a cue list ("asked", "ask_back") found in the text, in any language switched on
  written(kind)       the languages whose words cover a correction of the catalog, switched on or not
"""

from __future__ import annotations

PENDING = ("fr", "es", "de", "pt", "ru", "zh", "ja")
_STATE: dict[str, tuple[str, ...]] = {"codes": ()}

# the catalog kind each cue list serves (catalog.Entry.pending names the languages that wrote one)
KIND_OF = {"ask_back": "deflection"}


def configure(codes) -> None:
    """The languages switched on: agent.correction_languages, a list of codes (an object with codes() too)."""
    codes = codes.codes() if hasattr(codes, "codes") else codes
    asked = {str(code).lower()[:2] for code in (codes or []) if isinstance(code, str)}
    _STATE["codes"] = tuple(code for code in PENDING if code in asked)
    from engine.assistant.corrections import catalog

    catalog.entries.cache_clear()                       # the catalog says which languages each correction reads


def enabled() -> tuple[str, ...]:
    return _STATE["codes"]


def any_hit(key: str, text: str) -> bool:
    if not _STATE["codes"]:
        return False
    from engine.assistant.corrections.languages import phrases
    from engine.assistant.corrections.languages.words import WORDS

    return any(phrases.hit(WORDS[code].get(key), text, code) for code in _STATE["codes"])


def written(kind: str) -> tuple[str, ...]:
    """The languages of PENDING whose words cover the catalog kind `kind` (switched on or not)."""
    from engine.assistant.corrections.languages.words import WORDS

    keys = {key for key, served in KIND_OF.items() if served == kind}
    return tuple(code for code in PENDING if keys & set(WORDS[code]))


__all__ = ["KIND_OF", "PENDING", "any_hit", "configure", "enabled", "written"]
