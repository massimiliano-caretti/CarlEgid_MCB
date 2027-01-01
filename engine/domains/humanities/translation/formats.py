"""
One entry point for every translation format: detect(), read(), apply() translations, write() the translated file.

  read(path, fmt=None, target_language="", target_path=None)
      the Catalogue of a file; for a monolingual file (JSON, YAML, .properties, .strings, strings.xml) target_path
      names the existing translation of it (same keys), whose values become the units' targets
  apply(catalogue, translations, draft)
      translations {key: text} (plural units: {key: {"0": ..., "1": ...}} or {"one": ..., "other": ...}) set as the
      targets; draft=True marks them as drafts to review (machine / model translations); returns what was applied,
      the unknown keys and the placeholder / tag problems found
  write(catalogue, folder, stem, target_language, keep_untranslated=False)
      the translated file in folder (a new name, never replacing a file), plus the MO of a PO when asked;
      the draft marking of units.py applies (a state in the file, or "_DRAFT" in the name)

Read only: .sdlxliff / .mqxliff (their segment markup belongs to Trados / memoQ: export the targets as XLIFF 1.2 with
export_xliff() and import them there) and .mo (compiled: write a PO, then compile it).
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.humanities.translation import documents, gettext, keyvalue, xmlfmt
from engine.domains.humanities.translation.placeholders import check
from engine.domains.humanities.translation.units import Catalogue, TranslationFormatError
from engine.formats.common.budget import check_size

MAX_FILE_BYTES = 200 * 1024 * 1024
EXTENSIONS = {
    ".xlf": "xliff", ".xliff": "xliff", ".sdlxliff": "sdlxliff", ".mqxliff": "mqxliff", ".po": "po", ".pot": "pot",
    ".mo": "mo", ".ts": "qt", ".strings": "strings", ".xcstrings": "xcstrings", ".json": "json", ".yaml": "yaml",
    ".yml": "yaml", ".properties": "properties", ".docx": "docx", ".pptx": "pptx", ".xlsx": "xlsx", ".odt": "odt",
    ".odp": "odp", ".ods": "ods", ".srt": "srt", ".vtt": "vtt", ".xml": "xml",
}
READ_ONLY = {"sdlxliff": "the Trados segment markup", "mqxliff": "the memoQ segment markup",
             "mo": "a compiled catalogue"}
INDEXED_PLURALS = ("po", "pot", "mo", "qt")
FORMAT_NAMES = ("xliff", "sdlxliff", "mqxliff", "po", "pot", "mo", "qt", "android", "strings", "xcstrings", "json",
                "yaml", "properties", "docx", "pptx", "xlsx", "odt", "odp", "ods", "srt", "vtt")


def detect(path: Path, head: bytes = b"") -> str:
    fmt = EXTENSIONS.get(path.suffix.lower(), "")
    if fmt in ("qt", "xml", ""):
        head = head or path.read_bytes()[:4096]
        text = head.decode("utf-8", errors="replace")
        if "<TS" in text:
            return "qt"
        if "<resources" in text:
            return "android"
        if "<xliff" in text:
            return "xliff"
        if fmt == "qt":
            raise TranslationFormatError(f"{path.name} is not a Qt Linguist file (a TypeScript source?)")
        raise TranslationFormatError(f"{path.name}: not a known translation format ({', '.join(FORMAT_NAMES)})")
    return fmt


def read(path: Path, fmt: str | None = None, target_language: str = "", target_path: Path | None = None) -> Catalogue:
    path = Path(path)
    if not path.is_file():
        raise TranslationFormatError(f"file not found: {path}")
    check_size(path, MAX_FILE_BYTES, TranslationFormatError, "file too large: {name}")
    fmt = fmt or detect(path)
    if fmt in documents.DOCUMENT_FORMATS:
        catalogue = documents.read_document(path, fmt)
    else:
        data = path.read_bytes()
        catalogue = _read_bytes(data, fmt, target_language)
    catalogue.extra.setdefault("path", str(path))
    if target_language and not catalogue.target_language:
        catalogue.target_language = target_language
    if target_path is not None:
        merge_existing(catalogue, read(Path(target_path), fmt))
    return catalogue


def _read_bytes(data: bytes, fmt: str, target_language: str) -> Catalogue:
    if fmt in ("xliff", "sdlxliff", "mqxliff"):
        return xmlfmt.read_xliff(data, fmt)
    if fmt in ("po", "pot"):
        return gettext.catalogue_from_po(keyvalue.decode(data), fmt)
    if fmt == "mo":
        return gettext.read_mo(data)
    if fmt == "qt":
        return xmlfmt.read_qt(data)
    if fmt == "android":
        return xmlfmt.read_android(data)
    if fmt == "strings":
        return keyvalue.read_strings(data)
    if fmt == "xcstrings":
        return keyvalue.read_xcstrings(data, target_language)
    if fmt == "json":
        return keyvalue.read_json(data)
    if fmt == "yaml":
        return keyvalue.read_yaml(data)
    if fmt == "properties":
        return keyvalue.read_properties(data)
    if fmt in documents.SUBTITLE_FORMATS:
        return documents.read_subtitles(data, fmt)
    raise TranslationFormatError(f"unknown format {fmt!r} ({', '.join(FORMAT_NAMES)})")


def merge_existing(catalogue: Catalogue, existing: Catalogue) -> int:
    """The values of an existing translation (same keys) as targets of a monolingual catalogue."""
    values = {unit.key: unit for unit in existing.units}
    merged = 0
    for unit in catalogue.units:
        found = values.get(unit.key)
        if found is None:
            continue
        if found.plural:
            unit.target_plural = dict(found.plural)
        else:
            unit.target = found.source
        merged += 1
    return merged


def apply(catalogue: Catalogue, translations: dict, draft: bool) -> dict:
    """Set targets from {key: text}; the report: applied, unknown keys, placeholder problems per key."""
    by_key = {unit.key: unit for unit in catalogue.units}
    applied, unknown, problems = 0, [], {}
    for key, value in (translations or {}).items():
        unit = by_key.get(str(key))
        if unit is None:
            unknown.append(str(key))
            continue
        if isinstance(value, (dict, list)):
            items = list(value.items()) if isinstance(value, dict) else list(enumerate(value))
            forms = {str(k): str(v) for k, v in items}
            if catalogue.format in INDEXED_PLURALS and not all(k.isdigit() for k in forms):
                forms = {str(i): v for i, v in enumerate(forms.values())}      # gettext / Qt: forms by index
            elif catalogue.format not in INDEXED_PLURALS and all(k.isdigit() for k in forms):
                # Android / xcstrings / ICU take categories: a list ("0", "1") gets the source's categories when
                # it has as many forms, else it is refused (it was written as invalid quantities) (review 2026-10-29)
                categories = list(unit.plural or {})
                if len(categories) != len(forms):
                    problems[unit.key] = [f"plural forms given as a list: give them by category "
                                          f"({', '.join(categories) or 'one, other'})"]
                    continue
                forms = dict(zip(categories, forms.values()))
            unit.target_plural = forms
            found = plural_problems(unit, forms)
        else:
            unit.target = str(value)
            found = check(unit.source, unit.target)
        unit.draft = bool(draft)
        if found:
            problems[unit.key] = found
        applied += 1
    return {"applied": applied, "unknown_keys": unknown[:50], "placeholder_problems": problems}


def plural_problems(unit, forms: dict[str, str]) -> list[str]:
    """The last (general) plural form must keep every placeholder of the source's general form; the other forms
    may drop the number ("un file") but must not add placeholders."""
    source = unit.plural.get("other", unit.source) if unit.plural else unit.source
    values = list(forms.values())
    problems = []
    for index, form in enumerate(values):
        found = check(source, form)
        problems += found if index == len(values) - 1 else [p for p in found if p.startswith("not in the source")]
    return problems


def output_name(catalogue: Catalogue, stem: str, target_language: str) -> tuple[str, str]:
    """(stem, suffix) of the translated file."""
    fmt = catalogue.format
    language = target_language or catalogue.target_language or "target"
    drafts = any(u.draft and u.translated for u in catalogue.units)
    suffix = {"pot": ".po", "qt": ".ts", "xliff": ".xlf", "android": ".xml"}.get(fmt, f".{fmt}")
    if fmt == "yaml":
        suffix = Path(catalogue.extra.get("path", "x.yaml")).suffix or ".yaml"
    name = f"{stem}_{language}"
    if drafts and not catalogue.has_states:
        name += "_DRAFT"
    return name, suffix


def write(catalogue: Catalogue, folder: Path, stem: str, target_language: str = "",
          keep_untranslated: bool = False, compile_mo: bool = False) -> list[Path]:
    from engine.tools.media.subtitles import unique_output

    fmt = catalogue.format
    if fmt in READ_ONLY:
        raise TranslationFormatError(f"{fmt} is read only here ({READ_ONLY[fmt]}): export the translations as "
                                     "XLIFF 1.2 and import them in the original tool")
    name, suffix = output_name(catalogue, stem, target_language)
    output = unique_output(folder, name, suffix)
    language = target_language or catalogue.target_language
    if fmt in documents.DOCUMENT_FORMATS:
        documents.write_document(catalogue, output)
        return [output]
    if fmt == "xliff":
        data = xmlfmt.write_xliff(catalogue, language)
    elif fmt in ("po", "pot"):
        data = gettext.write_po(catalogue, language).encode("utf-8")
    elif fmt == "qt":
        data = xmlfmt.write_qt(catalogue, language)
    elif fmt == "android":
        data = xmlfmt.write_android(catalogue, keep_untranslated)
    elif fmt == "strings":
        data = keyvalue.write_strings(catalogue, keep_untranslated)
    elif fmt == "xcstrings":
        data = keyvalue.write_xcstrings(catalogue, language)
    elif fmt in ("json", "yaml"):
        data = keyvalue.write_tree(catalogue, language, keep_untranslated)
    elif fmt == "properties":
        data = keyvalue.write_properties(catalogue, keep_untranslated)
    elif fmt in documents.SUBTITLE_FORMATS:
        data = documents.write_subtitles(catalogue)
    else:
        raise TranslationFormatError(f"cannot write {fmt}")
    output.write_bytes(data)
    written = [output]
    if compile_mo and fmt in ("po", "pot"):
        mo = unique_output(folder, output.stem, ".mo")
        mo.write_bytes(gettext.compile_mo(catalogue, language))
        written.append(mo)
    return written


def export_xliff(catalogue: Catalogue, folder: Path, stem: str, source_language: str, target_language: str) -> Path:
    """Any catalogue as an XLIFF 1.2 file for another CAT tool (ids = unit keys, drafts marked)."""
    from engine.tools.media.subtitles import unique_output

    output = unique_output(folder, f"{stem}_{target_language or 'target'}", ".xlf")
    output.write_bytes(xmlfmt.xliff_from_units(catalogue.units, source_language or catalogue.source_language,
                                               target_language or catalogue.target_language,
                                               Path(catalogue.extra.get("path", stem)).name))
    return output
