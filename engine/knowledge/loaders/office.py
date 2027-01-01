"""
Office formats beyond Word / PowerPoint / Excel / ODT through their Python packages (document_loaders.py).

  OpenDocument          spreadsheets (ods / ots / fods: one Markdown table per sheet, repeated rows and columns
                        expanded within MAX_SHEET_COLUMNS / MAX_SPREADSHEET_ROWS), presentations (odp / otp / fodp:
                        one section per slide with its tables and speaker notes), drawings (odg / otg / fodg: one
                        section per page); the flat single-XML variants (fodt, fods, fodp, fodg) too
  OOXML without         Word (docx docm dotx dotm) and PowerPoint (pptx pptm ppsx ppsm potx potm) read from their
  the packages          XML parts: headings (by style name or outline level), paragraphs, tables, slide order from
                        presentation.xml, speaker notes. Used for the macro-enabled and template variants (the
                        packages refuse them) and when python-docx / python-pptx are missing. Macros are never run:
                        only the XML text parts are read
  legacy and other      doc dot wpd wps wri lwp hwp abw sxw..., xls xlt xlsb wk1 wks dif slk dbf sxc..., ppt pot pps
  office formats        sxi..., vsd vsdx pub cdr sxd...: converted by LibreOffice to OpenDocument (macros disabled,
                        sandboxed: engine/formats/common/programs.py), then read as above
  Apple iWork           pages / numbers / key: the QuickLook preview PDF when the package has one, the XML of the
                        iWork '09 format, else LibreOffice (libetonyek), else a message (export it as PDF or Office)
  XPS / OXPS            pure Python (the Glyphs of every FixedPage, in the order of the document sequence, grouped
                        in lines); MuPDF (mutool) when the pages have no Unicode text
"""

from __future__ import annotations

import gzip
import html
import importlib.util
import io
import logging
import posixpath
import re
import tempfile
import zipfile
from pathlib import Path
from xml.etree.ElementTree import ParseError

from engine.knowledge.loaders.documents import (DUBLIN_CORE, MAX_SPREADSHEET_ROWS, ODF_OFFICE, ODF_TABLE, ODF_TEXT, LoadedDocument,
                                               Section, _iso_date, _odf_text, load_odt_document, load_pdf_document,
                                               markdown_table, odf_metadata, odf_roots)
from engine.formats.common.programs import has_program, libreoffice_convert, missing_message, mutool_pages
from engine.formats.common.safety import FormatUnavailable, SafeZip, UnsafeDocument, check_xml

logger = logging.getLogger(__name__)

ODF_DRAW = "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
ODF_PRESENTATION = "urn:oasis:names:tc:opendocument:xmlns:presentation:1.0"
MAX_SHEET_COLUMNS = 256                 # repeated cells beyond this are dropped (a row "repeated" to column 16384)
MAX_XPS_PAGES = 5000


# ---------------------------------------------------------------------------
# OpenDocument spreadsheets, presentations, drawings
# ---------------------------------------------------------------------------

def _repeat(element, attribute: str, limit: int) -> int:
    try:
        return max(1, min(int(element.get(f"{{{ODF_TABLE}}}{attribute}") or 1), limit))
    except ValueError:
        return 1


def _odf_sheet_rows(table) -> list[list[str]]:
    rows: list[list[str]] = []
    for row in table.iter(f"{{{ODF_TABLE}}}table-row"):
        cells: list[str] = []
        for cell in row:
            if cell.tag not in (f"{{{ODF_TABLE}}}table-cell", f"{{{ODF_TABLE}}}covered-table-cell"):
                continue
            value = " ".join(_odf_text(p).strip() for p in cell.iter(f"{{{ODF_TEXT}}}p")).strip() \
                or cell.get(f"{{{ODF_OFFICE}}}value") or ""
            cells += [value] * _repeat(cell, "number-columns-repeated", MAX_SHEET_COLUMNS - len(cells))
            if len(cells) >= MAX_SHEET_COLUMNS:
                break
        while cells and not cells[-1]:
            cells.pop()
        if cells:
            rows += [cells] * _repeat(row, "number-rows-repeated", MAX_SPREADSHEET_ROWS - len(rows))
        if len(rows) >= MAX_SPREADSHEET_ROWS:
            break
    return rows


def _odf_body(content, kind: str):
    body = content.find(f"{{{ODF_OFFICE}}}body/{{{ODF_OFFICE}}}{kind}")
    if body is None:
        raise ValueError(f"not an OpenDocument {kind}: no office:{kind} body")
    return body


def load_ods_document(path: Path) -> LoadedDocument:
    content, meta = odf_roots(path)
    sections = []
    for table in _odf_body(content, "spreadsheet").findall(f"{{{ODF_TABLE}}}table"):
        name = table.get(f"{{{ODF_TABLE}}}name") or f"Sheet{len(sections) + 1}"
        markdown = markdown_table(_odf_sheet_rows(table), f"sheet '{name}'")
        if markdown:
            sections.append(Section(markdown, f"sheet '{name}'"))
    title, date, author = odf_metadata(meta)
    return LoadedDocument(sections, title, date, [], author, "odf-xml")


def _odf_page_text(page) -> tuple[list[str], list[str]]:
    """(texts, speaker notes) of a slide or a drawing page, tables as Markdown, lists as items."""
    parts: list[str] = []
    notes: list[str] = []

    def walk(element, in_notes: bool) -> None:
        for child in element:
            target = notes if in_notes else parts
            if child.tag == f"{{{ODF_PRESENTATION}}}notes":
                walk(child, True)
            elif child.tag == f"{{{ODF_TABLE}}}table":
                rows = [[" ".join(_odf_text(p).strip() for p in cell.iter(f"{{{ODF_TEXT}}}p"))
                         for cell in row.iter(f"{{{ODF_TABLE}}}table-cell")] for row in child.iter(f"{{{ODF_TABLE}}}table-row")]
                table = markdown_table(rows)
                if table:
                    target.append(table)
            elif child.tag == f"{{{ODF_TEXT}}}list":
                target += [f"- {text}" for text in (_odf_text(p).strip() for p in child.iter(f"{{{ODF_TEXT}}}p")) if text]
            elif child.tag in (f"{{{ODF_TEXT}}}p", f"{{{ODF_TEXT}}}h"):
                text = _odf_text(child).strip()
                if text:
                    target.append(text)
            else:
                walk(child, in_notes)

    walk(page, False)
    return parts, notes


def _load_odf_pages(path: Path, kind: str, label: str) -> LoadedDocument:
    content, meta = odf_roots(path)
    sections = []
    for number, page in enumerate(_odf_body(content, kind).findall(f"{{{ODF_DRAW}}}page"), 1):
        parts, notes = _odf_page_text(page)
        if notes:
            parts.append("Speaker notes: " + " ".join(notes))
        if parts:
            sections.append(Section("\n".join(parts), f"{label} {number}"))
    title, date, author = odf_metadata(meta)
    return LoadedDocument(sections, title, date, [], author, "odf-xml")


def load_odp_document(path: Path) -> LoadedDocument:
    return _load_odf_pages(path, "presentation", "slide")


def load_odg_document(path: Path) -> LoadedDocument:
    return _load_odf_pages(path, "drawing", "page")


def load_flat_odf_document(path: Path) -> LoadedDocument:
    """Flat OpenDocument (one XML file): by the body it holds."""
    loaders = {"text": load_odt_document, "spreadsheet": load_ods_document, "presentation": load_odp_document,
               "drawing": load_odg_document}
    content, _meta = odf_roots(path)
    body = content.find(f"{{{ODF_OFFICE}}}body")
    kind = next((child.tag.rsplit("}", 1)[-1] for child in body), "") if body is not None else ""
    if kind not in loaders:
        raise ValueError("flat OpenDocument without a text, spreadsheet, presentation or drawing body")
    return loaders[kind](path)


# ---------------------------------------------------------------------------
# OOXML Word and PowerPoint from their XML parts
# ---------------------------------------------------------------------------

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
DCTERMS = "http://purl.org/dc/terms/"
BODY_TEXT_OUTLINE_LEVEL = "9"


def _core_properties(archive: SafeZip) -> tuple[str, str, str]:
    """(title, date, author) of docProps/core.xml."""
    if "docProps/core.xml" not in archive:
        return "", "", ""
    core = archive.xml("docProps/core.xml")

    def value(namespace: str, name: str) -> str:
        found = core.find(f"{{{namespace}}}{name}")
        return (found.text or "").strip() if found is not None else ""

    return value(DUBLIN_CORE, "title"), _iso_date(value(DCTERMS, "modified") or value(DCTERMS, "created")), value(DUBLIN_CORE, "creator")


def _word_paragraph(paragraph) -> str:
    parts = []
    for element in paragraph.iter():
        tag = element.tag
        if tag == f"{{{W}}}t":
            parts.append(element.text or "")
        elif tag == f"{{{W}}}tab":
            parts.append("\t")
        elif tag in (f"{{{W}}}br", f"{{{W}}}cr"):
            parts.append("\n")
    return "".join(parts)


def load_ooxml_word_document(path: Path) -> LoadedDocument:
    """A Word document from word/document.xml: headings, paragraphs and tables in their order."""
    with SafeZip(path) as archive:
        root = archive.xml("word/document.xml")
        styles: dict[str, str] = {}
        if "word/styles.xml" in archive:
            for style in archive.xml("word/styles.xml").iter(f"{{{W}}}style"):
                name = style.find(f"{{{W}}}name")
                styles[style.get(f"{{{W}}}styleId") or ""] = (name.get(f"{{{W}}}val") if name is not None else "") or ""
        title, date, author = _core_properties(archive)
    body = root.find(f"{{{W}}}body")
    sections, current, heading = [], [], "start"

    def close() -> None:
        if current:
            sections.append(Section("\n".join(current), f"section '{heading}'"))

    def visit(children) -> None:
        nonlocal current, heading
        for child in children:
            if child.tag == f"{{{W}}}p":
                text = _word_paragraph(child)
                properties = child.find(f"{{{W}}}pPr")
                style_id = ""
                outline = None
                if properties is not None:
                    style = properties.find(f"{{{W}}}pStyle")
                    style_id = style.get(f"{{{W}}}val") if style is not None else ""
                    outline = properties.find(f"{{{W}}}outlineLvl")
                style_name = (styles.get(style_id or "", style_id or "") or "").lower()
                # Outline level 9 is Word's "body text" level, not a heading
                outlined = outline is not None and outline.get(f"{{{W}}}val") != BODY_TEXT_OUTLINE_LEVEL
                if text.strip() and (style_name.startswith(("heading", "title")) or outlined):
                    close()
                    current, heading = [], text.strip()[:60]
                if text.strip():
                    current.append(text)
            elif child.tag == f"{{{W}}}tbl":
                rows = [[" ".join(_word_paragraph(p).strip() for p in cell.iter(f"{{{W}}}p")).strip()
                         for cell in row.findall(f"{{{W}}}tc")] for row in child.findall(f"{{{W}}}tr")]
                table = markdown_table(rows)
                if table:
                    current.append(table)
            elif child.tag == f"{{{W}}}sdt":
                content = child.find(f"{{{W}}}sdtContent")
                if content is not None:
                    visit(list(content))

    visit(list(body) if body is not None else [])
    close()
    return LoadedDocument(sections, title, date, [], author, "ooxml-xml")


def _part_path(base: str, target: str) -> str:
    """A relationship target resolved against the folder of the part that names it."""
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), target))


def _relationships(archive: SafeZip, part: str) -> list[tuple[str, str, str]]:
    """(id, type, resolved target) of the relationships of a part."""
    rels = posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")
    if rels not in archive:
        return []
    return [(rel.get("Id") or "", rel.get("Type") or "", _part_path(part, rel.get("Target") or ""))
            for rel in archive.xml(rels) if rel.get("TargetMode") != "External"]


def _slide_texts(root) -> list[str]:
    parts: list[str] = []

    def walk(element) -> None:
        for child in element:
            if child.tag == f"{{{A}}}tbl":
                rows = [[" ".join("".join(t.text or "" for t in cell.iter(f"{{{A}}}t")).split())
                         for cell in row.findall(f"{{{A}}}tc")] for row in child.findall(f"{{{A}}}tr")]
                table = markdown_table(rows)
                if table:
                    parts.append(table)
            elif child.tag == f"{{{A}}}p":
                text = "".join(t.text or "" for t in child.iter(f"{{{A}}}t")).strip()
                if text:
                    parts.append(text)
            else:
                walk(child)

    walk(root)
    return parts


def load_ooxml_slides_document(path: Path) -> LoadedDocument:
    """A PowerPoint deck from its XML: slides in the order of presentation.xml, tables, speaker notes."""
    with SafeZip(path) as archive:
        presentation = "ppt/presentation.xml"
        targets = {rel_id: target for rel_id, _type, target in _relationships(archive, presentation)}
        order = [targets.get(slide.get(f"{{{R}}}id") or "") for slide in archive.xml(presentation).iter(f"{{{P}}}sldId")]
        sections = []
        for number, slide in enumerate((name for name in order if name and name in archive), 1):
            parts = _slide_texts(archive.xml(slide))
            for _rel_id, kind, target in _relationships(archive, slide):
                if kind.endswith("/notesSlide") and target in archive:
                    notes = [text for text in _slide_texts(archive.xml(target)) if not text.isdigit()]
                    if notes:
                        parts.append("Speaker notes: " + " ".join(notes))
            if parts:
                sections.append(Section("\n".join(parts), f"slide {number}"))
        title, date, author = _core_properties(archive)
    return LoadedDocument(sections, title, date, [], author, "ooxml-xml")


# ---------------------------------------------------------------------------
# LibreOffice conversions (legacy and other office formats)
# ---------------------------------------------------------------------------

WRITER_FORMATS = (".doc", ".dot", ".wpd", ".wps", ".wri", ".lwp", ".hwp", ".abw", ".zabw", ".sxw", ".stw", ".sdw", ".602",
                  ".mcw", ".cwk", ".uot", ".wpt")
CALC_FORMATS = (".xls", ".xlt", ".xlsb", ".wk1", ".wks", ".123", ".wb2", ".qpw", ".dif", ".slk", ".sylk", ".dbf", ".sxc",
                ".stc", ".sdc", ".uos")
IMPRESS_FORMATS = (".ppt", ".pot", ".pps", ".sxi", ".sti", ".sdd", ".uop")
DRAW_FORMATS = (".vsd", ".vsdx", ".vsdm", ".vdx", ".pub", ".cdr", ".sxd", ".std", ".sda")
LIBREOFFICE_TARGETS = {**{s: "odt" for s in WRITER_FORMATS}, **{s: "ods" for s in CALC_FORMATS},
                       **{s: "odp" for s in IMPRESS_FORMATS}, **{s: "odg" for s in DRAW_FORMATS},
                       ".xlsx": "ods", ".xlsm": "ods", ".xltx": "ods", ".xltm": "ods", ".rtf": "odt",
                       ".pages": "odt", ".numbers": "ods", ".key": "odp"}
ODF_READERS = {"odt": load_odt_document, "ods": load_ods_document, "odp": load_odp_document, "odg": load_odg_document}


def load_libreoffice_document(path: Path) -> LoadedDocument:
    """The file converted by LibreOffice to OpenDocument in a temporary folder, read by the ODF readers."""
    target = LIBREOFFICE_TARGETS.get(path.suffix.lower(), "odt")
    with tempfile.TemporaryDirectory(prefix="carlegid-office-") as tmp:
        document = ODF_READERS[target](libreoffice_convert(path, target, Path(tmp)))
    document.extractor = "libreoffice"
    return document


# ---------------------------------------------------------------------------
# Apple iWork (Pages, Numbers, Keynote)
# ---------------------------------------------------------------------------

IWORK_LEGACY_PARTS = ("index.xml", "index.apxl", "index.xml.gz", "index.apxl.gz")
MAX_IWORK_XML = 64 * 1024 * 1024


def _iwork_legacy_text(data: bytes) -> list[Section]:
    """Text of the XML of an iWork '09 document: the paragraph elements, tags and style data dropped."""
    markup = check_xml(data).decode("utf-8", errors="replace")
    markup = re.sub(r"<sf:(styles|stylesheet|anon-styles|metadata|calc-engine)\b.*?</sf:\1>", " ", markup, flags=re.DOTALL)
    text = re.sub(r"</(?:sf:p|sf:li|sf:cell|sf:t|sf:text-body|key:text)\s*>|<sf:br\s*/>|<sf:lnbr\s*/>", "\n", markup)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)                        # once: "&amp;lt;" stays the text "&lt;"; &#233; becomes é
    lines = [" ".join(line.split()) for line in text.splitlines()]
    lines = [line for line in lines if line]
    return [Section("\n".join(lines[i:i + 80]), f"lines {i + 1}-{min(i + 80, len(lines))}") for i in range(0, len(lines), 80)]


def load_iwork_document(path: Path) -> LoadedDocument:
    if zipfile.is_zipfile(path):
        with SafeZip(path) as archive:
            names = {name.lower(): name for name in archive.namelist()}
            preview = names.get("quicklook/preview.pdf") or names.get("preview.pdf")
            legacy = next((names[part] for part in IWORK_LEGACY_PARTS if part in names), None)
            preview_bytes = archive.read(preview) if preview and importlib.util.find_spec("pypdf") else None
            legacy_bytes = archive.read(legacy, MAX_IWORK_XML) if legacy else None
        if legacy_bytes is not None:
            if legacy.lower().endswith(".gz"):
                with gzip.GzipFile(fileobj=io.BytesIO(legacy_bytes)) as handle:
                    legacy_bytes = handle.read(MAX_IWORK_XML + 1)
                if len(legacy_bytes) > MAX_IWORK_XML:
                    raise UnsafeDocument("iWork XML too large (possible decompression bomb)")
            sections = _iwork_legacy_text(legacy_bytes)
            if sections:
                return LoadedDocument(sections, extractor="iwork-xml")
        if preview_bytes is not None:
            with tempfile.TemporaryDirectory(prefix="carlegid-iwork-") as tmp:
                pdf = Path(tmp) / "preview.pdf"
                pdf.write_bytes(preview_bytes)
                document = load_pdf_document(pdf)
            document.extractor = "iwork-preview"
            if document.sections:
                return document
    if has_program("libreoffice"):
        return load_libreoffice_document(path)
    kind = {".pages": "Pages (as PDF or Word)", ".numbers": "Numbers (as PDF or Excel)",
            ".key": "Keynote (as PDF or PowerPoint)"}.get(path.suffix.lower(), "the Apple application")
    raise FormatUnavailable(f"{path.name} has no readable preview: export it from {kind}, or install LibreOffice to read "
                            f"it ({missing_message(('libreoffice',), path.suffix.lower())})")


# ---------------------------------------------------------------------------
# XPS / OpenXPS
# ---------------------------------------------------------------------------

def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _xps_sources(archive: SafeZip, part: str, element: str) -> list[str]:
    root = archive.xml(part)
    return [_part_path(part, node.get("Source") or "") for node in root.iter() if _local(node.tag) == element and node.get("Source")]


def _xps_page_order(archive: SafeZip) -> list[str]:
    names = archive.namelist()
    sequence = next((n for n in names if n.lower().endswith(".fdseq")), None)
    documents = _xps_sources(archive, sequence, "DocumentReference") if sequence else \
        sorted((n for n in names if n.lower().endswith(".fdoc")), key=str.lower)
    pages: list[str] = []
    for document in documents:
        found = archive.find(document)
        if found:
            pages += _xps_sources(archive, found, "PageContent")
    if not pages:
        pages = sorted((n for n in names if n.lower().endswith(".fpage")),
                       key=lambda n: [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", n.lower())])
    return pages[:MAX_XPS_PAGES]


def _xps_page_text(root) -> str:
    glyphs = []
    for node in root.iter():
        if _local(node.tag) != "Glyphs":
            continue
        text = node.get("UnicodeString") or ""
        text = text[2:] if text.startswith("{}") else text
        try:
            x, y = float(node.get("OriginX") or 0), float(node.get("OriginY") or 0)
        except ValueError:
            x = y = 0.0
        if text.strip():
            glyphs.append((round(y / 4), x, text))
    lines: dict[int, list[tuple[float, str]]] = {}
    for row, x, text in glyphs:
        lines.setdefault(row, []).append((x, text))
    return "\n".join(" ".join(text for _, text in sorted(items)) for _, items in sorted(lines.items()))


def load_xps_document(path: Path) -> LoadedDocument:
    sections, empty = [], []
    try:
        with SafeZip(path) as archive:
            for number, page in enumerate(_xps_page_order(archive), 1):
                found = archive.find(page)
                text = _xps_page_text(archive.xml(found)) if found else ""
                if len(text.strip()) >= 20:
                    sections.append(Section(text, f"page {number}"))
                else:
                    empty.append(number)
    except UnsafeDocument:
        raise
    except (zipfile.BadZipFile, KeyError, ValueError, ParseError) as exc:
        if not has_program("mupdf"):
            raise
        logger.info("XPS reader could not read %s (%s): MuPDF instead", path.name, exc)
        sections, empty = [], [1]
    if not sections and empty and has_program("mupdf"):
        with tempfile.TemporaryDirectory(prefix="carlegid-xps-") as tmp:
            pages = mutool_pages(path, Path(tmp), MAX_XPS_PAGES)
        sections = [Section(text, f"page {n}") for n, text in enumerate(pages, 1) if len(text.strip()) >= 20]
        empty = [n for n, text in enumerate(pages, 1) if len(text.strip()) < 20]
        return LoadedDocument(sections, pages_without_text=empty, extractor="mutool")
    return LoadedDocument(sections, pages_without_text=empty, extractor="xps-xml")
