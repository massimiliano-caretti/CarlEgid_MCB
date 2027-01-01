"""
The segment model shared by every translation format.

A Unit is one translatable string: `key` (its id in the file: XLIFF id, PO msgctxt + msgid, Android name, JSON path,
paragraph number of a document...), `source`, `target` (None = not translated), `plural` forms when the format has
them ({"one": ..., "other": ...} for the source; `target_plural` for the target), `note` (comments for translators),
`max_length` (a UI length limit declared by the file, 0 = none), `state` (the format's own state word, kept) and
`draft` (True = a machine / model translation that a person has not reviewed yet).

Draft marking (a draft is never shown as final): every writer of a format with a review state writes drafts with it
(XLIFF 1.2 state="needs-review-translation" + state-qualifier="leveraged-mt", XLIFF 2.x state="initial" +
subState="carlegid:draft", PO "#, fuzzy", Qt type="unfinished", .xcstrings state "needs_review"); formats without a
state (JSON, YAML, .properties, .strings, strings.xml, documents, subtitles) get "_DRAFT" in the output file name
and the tool result says DRAFT. `draft_summary` counts them for the report.
"""

from __future__ import annotations

from dataclasses import dataclass, field

MAX_UNITS = 200_000


class TranslationFormatError(ValueError):
    """The file cannot be read or written as a translation format (malformed, unsupported, too large)."""


@dataclass
class Unit:
    key: str
    source: str
    target: str | None = None
    note: str = ""
    context: str = ""
    max_length: int = 0
    state: str = ""
    draft: bool = False
    plural: dict[str, str] = field(default_factory=dict)
    target_plural: dict[str, str] = field(default_factory=dict)
    translatable: bool = True

    @property
    def translated(self) -> bool:
        return bool((self.target or "").strip()) or any(v.strip() for v in self.target_plural.values())

    def to_dict(self) -> dict:
        data = {"key": self.key, "source": self.source, "target": self.target}
        for name in ("note", "context", "state"):
            if getattr(self, name):
                data[name] = getattr(self, name)
        if self.max_length:
            data["max_length"] = self.max_length
        if self.plural:
            data["plural"] = self.plural
        if self.target_plural:
            data["target_plural"] = self.target_plural
        if self.draft:
            data["draft"] = True
        return data


@dataclass
class Catalogue:
    """The units of one file, with what its writer needs to write it back unchanged around them."""
    format: str
    units: list[Unit]
    source_language: str = ""
    target_language: str = ""
    bilingual: bool = True          # False: the file holds one language only (JSON, .strings, strings.xml...)
    has_states: bool = True         # False: drafts are marked in the output name, not in the file
    extra: dict = field(default_factory=dict)

    def translatable(self) -> list[Unit]:
        return [unit for unit in self.units if unit.translatable]

    def stats(self) -> dict:
        from engine.domains.humanities.translation.placeholders import word_count

        units = self.translatable()
        done = [u for u in units if u.translated]
        drafts = [u for u in done if u.draft]
        words = sum(word_count(u.source) for u in units)
        words_left = sum(word_count(u.source) for u in units if not u.translated)
        return {"format": self.format, "source_language": self.source_language,
                "target_language": self.target_language, "units": len(units), "translated": len(done),
                "untranslated": len(units) - len(done), "drafts_to_review": len(drafts),
                "source_words": words, "words_left": words_left,
                "progress_percent": round(100 * len(done) / len(units), 1) if units else 100.0}


def draft_summary(units: list[Unit]) -> str:
    drafts = sum(1 for unit in units if unit.draft and unit.translated)
    return (f"DRAFT: {drafts} segment(s) are machine / model translations to review (marked as drafts)"
            if drafts else "")
