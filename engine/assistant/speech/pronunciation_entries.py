"""
The entries of the pronunciation dictionary (engine/assistant/speech/pronunciation.py), checked before they are kept.

  word        the written form: a word or a few ("New York"), "*" for any letters ("Qwen*"), or, for the owner
              only, a regular expression among the shared entries (regex: true; no back-references, at most MAX_REGEX characters)
  say         how it is said, a plain respelling every voice can read ("gi pi u")
  ipa         optional phonemes (IPA) for the voices that take them: espeak Piper voices, Kokoro's English voices
  language    "" (every language) or the voice's language code ("it", "en"...)
  whole_word  only as a whole word (default) or inside other words too
  match_case  the case written must match (default: any case)
  on          the entry applies (switched off, it is kept)
"""

from __future__ import annotations

import re
from typing import Any

from engine.core.i18n import msg

EVERYONE, MINE = "everyone", "mine"
MAX_WORD, MAX_REGEX, MAX_SAY, MAX_IPA = 80, 200, 200, 200
MAX_EVERYONE, MAX_MINE = 2000, 500
LANGUAGE = re.compile(r"^[a-z]{2,3}$")
IPA_FORBIDDEN = re.compile(r"[\[\]()/\n\r]")          # would break [[ ... ]] or [say](/ipa/)
BACK_REFERENCE = re.compile(r"\\[1-9]|\(\?P=|\(\?P<_pd|\\g<|^\(\?[a-zA-Z]+\)")
FLAGS = ("whole_word", "match_case", "regex", "on")
DEFAULTS = {"whole_word": True, "match_case": False, "regex": False, "on": True}


def limit_of(scope: str) -> int:
    return MAX_EVERYONE if scope == EVERYONE else MAX_MINE


def matches_language(entry: dict, language: str) -> bool:
    wanted = entry.get("language") or ""
    return not wanted or wanted == language


def _text(value: Any) -> str:
    return " ".join(str(value).split()) if isinstance(value, (str, int, float)) else ""


def clean_entry(raw: Any, regex_allowed: bool) -> dict:
    """One entry as it is kept; ValueError (its text for the user) when it cannot be."""
    if not isinstance(raw, dict):
        raise ValueError(msg("A pronunciation entry must be an object"))
    word, say, ipa = _text(raw.get("word")), _text(raw.get("say")), _text(raw.get("ipa"))
    language = _text(raw.get("language")).lower()
    entry = {"word": word, "say": say, "ipa": ipa, "language": language,
             **{flag: bool(raw.get(flag, DEFAULTS[flag])) for flag in FLAGS}}
    if not word or not say:
        raise ValueError(msg("Every pronunciation entry needs a word and how to say it"))
    if language and not LANGUAGE.match(language):
        raise ValueError(msg("Unknown language code: {code}", code=language[:10]))
    if len(say) > MAX_SAY or len(ipa) > MAX_IPA:
        raise ValueError(msg("How a word is said can be at most {limit} characters", limit=MAX_SAY))
    if IPA_FORBIDDEN.search(ipa):
        raise ValueError(msg("The phonemes cannot contain brackets, parentheses or slashes: {word}", word=word))
    if entry["regex"]:
        _check_regex(word, regex_allowed)
    elif len(word) > MAX_WORD:
        raise ValueError(msg("A word can be at most {limit} characters", limit=MAX_WORD))
    elif not word.replace("*", "").strip():
        raise ValueError(msg("A word cannot be only wildcards"))
    return entry


def _check_regex(word: str, allowed: bool) -> None:
    if not allowed:
        raise ValueError(msg("Regular expressions are only for the shared entries, which the owner edits"))
    if len(word) > MAX_REGEX or BACK_REFERENCE.search(word):
        raise ValueError(msg("This regular expression is not allowed (at most {limit} characters, no "
                             "back-references or global flags): {word}", limit=MAX_REGEX, word=word[:60]))
    try:
        compiled = re.compile(word)
    except re.error as exc:
        raise ValueError(msg("This regular expression is not valid: {error}", error=str(exc)[:80])) from exc
    if compiled.match(""):
        raise ValueError(msg("This regular expression matches empty text: {word}", word=word[:60]))


def clean_entries(raw: Any, regex_allowed: bool, strict: bool, limit: int = MAX_EVERYONE) -> list[dict]:
    """The entries as they are kept. strict (a save): the first wrong entry raises ValueError; not strict (the file
    read at start): a wrong entry is skipped, the others still apply."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        if strict:
            raise ValueError(msg("The pronunciation entries must be a list"))
        return []
    if strict and len(raw) > limit:
        raise ValueError(msg("At most {limit} pronunciation entries", limit=limit))
    kept = []
    for item in raw[:limit]:
        try:
            kept.append(clean_entry(item, regex_allowed))
        except ValueError:
            if strict:
                raise
    return kept


__all__ = ["EVERYONE", "MINE", "clean_entries", "clean_entry", "limit_of", "matches_language"]
