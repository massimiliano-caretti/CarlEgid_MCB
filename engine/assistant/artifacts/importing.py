"""
Office files made into artifacts (docs/ARTIFACTS.md §5): an uploaded spreadsheet, document or presentation becomes
the source files of a spreadsheet, document, slides or dashboard artifact. Formats Python cannot read go through
LibreOffice first (kinds/office.py: CarlEgid's sandboxed path, macros disabled, no network, time limits).

  KINDS_BY_SUFFIX          the kind a file becomes when the caller names none
  import_file(name, data, kind=None)  Imported(kind, title, files {path: text | bytes}); ImportRefused with the reason
                           spreadsheet  .xlsx .xlsm (openpyxl: values, formulas with their cached values, formats);
                                        .ods .xls .numbers .fods (LibreOffice -> .xlsx); .csv .tsv .txt (text)
                           document     .docx (python-docx: headings, lists, tables, links, pictures); .odt .rtf
                                        .doc .pages .wpd .fodt (LibreOffice -> .docx); .md .markdown .txt (as given)
                           slides       .pptx (python-pptx: titles, bullets, tables, notes); .odp .ppt .key .fodp
                                        (LibreOffice -> .pptx)
                           dashboard    a spreadsheet or CSV as data.csv (the active sheet's values) with a chart and a
                                        table of it (the page also shows the sortable, filterable table)
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass, field
from pathlib import PurePath

from engine.assistant.artifacts.kinds import office, sheet_model

MAX_IMPORT_BYTES = 50 * 1024 * 1024
SHEET_NATIVE, SHEET_OFFICE, SHEET_TEXT = (".xlsx", ".xlsm"), (".ods", ".xls", ".numbers", ".fods"), (".csv", ".tsv")
DOC_NATIVE, DOC_OFFICE, DOC_TEXT = (".docx",), (".odt", ".rtf", ".doc", ".pages", ".wpd", ".fodt"), (".md", ".markdown",
                                                                                                  ".txt")
DECK_NATIVE, DECK_OFFICE = (".pptx",), (".odp", ".ppt", ".key", ".fodp")
KINDS_BY_SUFFIX = {
    **{suffix: "spreadsheet" for suffix in SHEET_NATIVE + SHEET_OFFICE + SHEET_TEXT},
    **{suffix: "document" for suffix in DOC_NATIVE + DOC_OFFICE + DOC_TEXT},
    **{suffix: "slides" for suffix in DECK_NATIVE + DECK_OFFICE},
}
IMPORTABLE = {"spreadsheet": SHEET_NATIVE + SHEET_OFFICE + SHEET_TEXT + (".txt",),
              "dashboard": SHEET_NATIVE + SHEET_OFFICE + SHEET_TEXT,
              "document": DOC_NATIVE + DOC_OFFICE + DOC_TEXT, "slides": DECK_NATIVE + DECK_OFFICE}


class ImportRefused(ValueError):
    """The file cannot become an artifact (the text says why: the format, a missing program, a broken file)."""


@dataclass(frozen=True)
class Imported:
    kind: str
    title: str
    files: dict[str, str | bytes] = field(default_factory=dict)


def _text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _office(data: bytes, suffix: str, target: str) -> bytes:
    try:
        return office.convert(data, suffix, target)
    except office.OfficeFailed as error:
        raise ImportRefused(str(error)) from None


# ----- the kinds ---------------------------------------------------------------------------------------------------

def _book(data: bytes, suffix: str, name: str) -> dict:
    if suffix in SHEET_TEXT or suffix == ".txt":
        text = _text(data)
        if suffix == ".tsv":
            return sheet_model.from_rows(csv.reader(io.StringIO(text), delimiter="\t"), name)
        return sheet_model.from_csv(text, name)
    from engine.assistant.artifacts.kinds.sheet_xlsx import missing_openpyxl, xlsx_to_book

    missing = missing_openpyxl()
    if missing:
        raise ImportRefused(missing)
    if suffix in SHEET_OFFICE:
        data = _office(data, suffix, "xlsx")
    try:
        return xlsx_to_book(data)
    except Exception as error:          # openpyxl raises many kinds of errors on a broken file
        raise ImportRefused(f"the spreadsheet could not be read: {str(error)[:200]}") from None


def _document(data: bytes, suffix: str) -> dict[str, str | bytes]:
    if suffix in DOC_TEXT:
        return {"index.md": _text(data)}
    from engine.assistant.artifacts.kinds.doc_import import docx_to_markdown, missing_docx

    missing = missing_docx()
    if missing:
        raise ImportRefused(missing)
    if suffix in DOC_OFFICE:
        data = _office(data, suffix, "docx")
    try:
        markdown, images = docx_to_markdown(data)
    except Exception as error:          # python-docx raises many kinds of errors on a broken file
        raise ImportRefused(f"the document could not be read: {str(error)[:200]}") from None
    return {"index.md": markdown, **images}


def _slides(data: bytes, suffix: str) -> dict[str, str | bytes]:
    from engine.assistant.artifacts.kinds.slides_pptx import missing_pptx, pptx_to_markdown

    missing = missing_pptx()
    if missing:
        raise ImportRefused(missing)
    if suffix in DECK_OFFICE:
        data = _office(data, suffix, "pptx")
    try:
        return {"slides.md": pptx_to_markdown(data)}
    except Exception as error:          # python-pptx raises many kinds of errors on a broken file
        raise ImportRefused(f"the presentation could not be read: {str(error)[:200]}") from None


def dashboard_files(book: dict, title: str) -> dict[str, str]:
    """data.csv (the active sheet's values) and a dashboard.json: a bar chart of the first number column(s) by the
    first text column when there are both, else a table chart (the page's data view lists the rows either way)."""
    data = sheet_model.csv_text(book, book.get("active", 0))
    rows = list(csv.reader(io.StringIO(data)))
    if not rows or not rows[0]:
        raise ImportRefused("the sheet is empty")
    header, body = rows[0], rows[1:]

    def numeric(index: int) -> bool:
        values = [row[index] for row in body if index < len(row) and row[index].strip()]
        return bool(values) and all(sheet_model.typed(value) and isinstance(sheet_model.typed(value).get("v"),
                                                                           (int, float)) for value in values)
    numbers = [name for index, name in enumerate(header) if name and numeric(index)]
    labels = [name for index, name in enumerate(header) if name and not numeric(index)]
    charts: list[dict] = []
    if numbers and labels and body:
        charts.append({"type": "bar", "title": ", ".join(numbers[:3]), "data": "data.csv", "x": labels[0],
                       "y": numbers[:3], "wide": True})
    if not charts:                       # no chart to draw: the table (the page shows the data view under it anyway)
        charts.append({"type": "table", "title": title, "data": "data.csv", "wide": True})
    return {"dashboard.json": json.dumps({"title": title, "charts": charts}, ensure_ascii=False, indent=2),
            "data.csv": data}


def import_file(name: str, data: bytes, kind: str | None = None) -> Imported:
    """The kind, a title (the file name without its extension) and the source files of the artifact `data` makes."""
    path = PurePath(str(name or "file").replace("\\", "/"))
    suffix, title = path.suffix.lower(), (path.stem.strip() or "Imported")[:200]
    if len(data) > MAX_IMPORT_BYTES:
        raise ImportRefused(f"the file is larger than {MAX_IMPORT_BYTES // (1024 * 1024)} MB")
    wanted = kind or KINDS_BY_SUFFIX.get(suffix)
    if wanted not in IMPORTABLE:
        raise ImportRefused(f"{suffix or 'this file'} cannot become an artifact; importable: "
                            + ", ".join(sorted(KINDS_BY_SUFFIX)))
    if suffix not in IMPORTABLE[wanted]:
        raise ImportRefused(f"a {wanted} is made from " + ", ".join(IMPORTABLE[wanted]) + f", not {suffix or 'this'}")
    if wanted == "spreadsheet":
        files: dict[str, str | bytes] = {sheet_model.ENTRY: json.dumps(_book(data, suffix, title), ensure_ascii=False)}
    elif wanted == "dashboard":
        files = dict(dashboard_files(_book(data, suffix, title), title))
    elif wanted == "document":
        files = _document(data, suffix)
    else:
        files = _slides(data, suffix)
    return Imported(wanted, title, files)
