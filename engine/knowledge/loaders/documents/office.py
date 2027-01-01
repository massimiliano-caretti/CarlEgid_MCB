"""Office Open XML: Word, PowerPoint, Excel."""

from __future__ import annotations

import zipfile
import zlib
from pathlib import Path

from engine.formats.common.safety import (DamagedDocument, check_zip_document)

from engine.knowledge.loaders.documents.model import (
    LoadedDocument,
    MAX_SPREADSHEET_ROWS,
    Section,
    _iso_date,
    markdown_table,
)


# ---------------------------------------------------------------------------
# Office documents: Word, OpenDocument, PowerPoint, Excel
# ---------------------------------------------------------------------------

def _office_properties(properties) -> tuple[str, str, str]:
    """(title, date, author) of the core properties of a Word / PowerPoint / Excel file."""
    try:
        return ((properties.title or "").strip(), _iso_date(properties.modified or properties.created),
                (properties.author or getattr(properties, "creator", "") or "").strip())
    except Exception:
        return "", "", ""


def load_docx_document(path: Path) -> LoadedDocument:
    """Sections at the headings; the tables stay where they are in the text, as Markdown tables."""
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    check_zip_document(path)
    try:
        document = docx.Document(str(path))
    except (zipfile.BadZipFile, KeyError, EOFError, NotImplementedError, zlib.error) as exc:   # damaged inside
        raise DamagedDocument(f"{path.name}: damaged document ({exc})") from None
    sections, current, heading = [], [], "start"

    def close() -> None:
        if current:
            sections.append(Section("\n".join(current), f"section '{heading}'"))

    for child in document.element.body.iterchildren():
        if child.tag.endswith("}p"):
            paragraph = Paragraph(child, document)
            text = paragraph.text.strip()
            style = paragraph.style.name.lower() if paragraph.style is not None else ""
            if style.startswith("heading") and text:
                close()
                current, heading = [], text[:60]
            if text:
                current.append(paragraph.text)
        elif child.tag.endswith("}tbl"):
            table = markdown_table([[cell.text for cell in row.cells] for row in Table(child, document).rows])
            if table:
                current.append(table)
    close()
    title, date, author = _office_properties(document.core_properties)
    return LoadedDocument(sections, title, date, [], author, "python-docx")


def load_docx(path: Path) -> list[Section]:
    return load_docx_document(path).sections


def load_pptx_document(path: Path) -> LoadedDocument:
    """One section per slide: its texts, its tables (Markdown) and its speaker notes."""
    from pptx import Presentation

    check_zip_document(path)
    try:
        presentation = Presentation(str(path))
    except (zipfile.BadZipFile, KeyError, EOFError, NotImplementedError, zlib.error) as exc:   # damaged inside
        raise DamagedDocument(f"{path.name}: damaged document ({exc})") from None
    sections = []
    for index, slide in enumerate(presentation.slides, 1):
        parts = []
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text_frame.text.strip():
                parts.append(shape.text_frame.text)
            elif getattr(shape, "has_table", False):
                table = markdown_table([[cell.text for cell in row.cells] for row in shape.table.rows])
                if table:
                    parts.append(table)
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                parts.append(f"Speaker notes: {notes}")
        if parts:
            sections.append(Section("\n".join(parts), f"slide {index}"))
    title, date, author = _office_properties(presentation.core_properties)
    return LoadedDocument(sections, title, date, [], author, "python-pptx")


def load_pptx(path: Path) -> list[Section]:
    return load_pptx_document(path).sections


def load_xlsx_document(path: Path) -> LoadedDocument:
    """One Markdown table per sheet (the first row is the header, repeated in every chunk by the chunker)."""
    from openpyxl import load_workbook

    check_zip_document(path)
    try:
        workbook = load_workbook(str(path), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, EOFError, NotImplementedError, zlib.error) as exc:   # damaged inside
        raise DamagedDocument(f"{path.name}: damaged document ({exc})") from None
    sections = []
    for sheet in workbook.worksheets:
        rows = []
        for index, row in enumerate(sheet.iter_rows(values_only=True)):
            if index >= MAX_SPREADSHEET_ROWS:
                break
            if any(value is not None for value in row):
                rows.append(list(row))
        table = markdown_table(rows, f"sheet '{sheet.title}'")
        if table:
            sections.append(Section(table, f"sheet '{sheet.title}'"))
    title, date, author = _office_properties(workbook.properties)
    workbook.close()
    return LoadedDocument(sections, title, date, [], author, "openpyxl")


def load_xlsx(path: Path) -> list[Section]:
    return load_xlsx_document(path).sections
