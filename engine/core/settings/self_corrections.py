"""
The languages of the persons' corrections beyond Italian and English (personality.correction_languages; TODO_LIST
R28.5; engine/assistant/corrections/languages): one switch per language, each OFF until a native reader has checked
its sheet (docs/review/R28.5-<code>.md, as R15.13). All off = Italian and English only, every check exactly as before.

The YAML may give the section as its switches ({fr: true}) or as a list of codes ([fr, es]); unknown keys raise.
"""

from __future__ import annotations

from dataclasses import dataclass, fields


@dataclass
class CorrectionLanguages:
    """Each language's words, written by me (a lower bound), are read only when its switch is on."""
    fr: bool = False                         # French: the persons' corrections in French talks and chats (docs/review/R28.5-fr.md); false = not read
    es: bool = False                         # Spanish: the persons' corrections in Spanish talks and chats (docs/review/R28.5-es.md); false = not read
    de: bool = False                         # German: the persons' corrections in German talks and chats (docs/review/R28.5-de.md); false = not read
    pt: bool = False                         # Portuguese: the persons' corrections in Portuguese talks and chats (docs/review/R28.5-pt.md); false = not read
    ru: bool = False                         # Russian: the persons' corrections in Russian talks and chats (docs/review/R28.5-ru.md); false = not read
    zh: bool = False                         # Chinese: the persons' corrections in Chinese talks and chats (docs/review/R28.5-zh.md); false = not read
    ja: bool = False                         # Japanese: the persons' corrections in Japanese talks and chats (docs/review/R28.5-ja.md); false = not read

    def codes(self) -> list[str]:
        """The languages switched on, in the order of the fields."""
        return [item.name for item in fields(self) if getattr(self, item.name) is True]


def correction_languages(value) -> CorrectionLanguages:
    """personality.correction_languages as its object: a dict of switches, a list of codes, None or the object."""
    if value is None:
        return CorrectionLanguages()
    known = set(CorrectionLanguages.__dataclass_fields__)
    if isinstance(value, (list, tuple)):
        value = {str(code): True for code in value}
    if isinstance(value, dict):
        unknown = sorted(set(map(str, value)) - known)
        if unknown:
            raise ValueError(f"Unknown settings in personality.correction_languages: {', '.join(unknown)}")
        return CorrectionLanguages(**{str(code): bool(on) for code, on in value.items()})
    return value


__all__ = ["CorrectionLanguages", "correction_languages"]
