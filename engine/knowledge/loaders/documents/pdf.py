"""PDF documents (pypdf, Docling when installed)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from engine.formats.common.safety import (DamagedDocument)

from engine.knowledge.loaders.documents.model import (
    LoadedDocument,
    QUALITY_OK,
    Section,
    _iso_date,
    logger,
    text_quality,
)
from engine.knowledge.loaders.documents.text import markdown_sections


# ---------------------------------------------------------------------------
# PDF (pypdf; Docling as an optional fallback for a poor text layer)
# ---------------------------------------------------------------------------

def load_pdf(path: Path) -> list[Section]:
    return load_pdf_document(path).sections


def _load_pdf_pypdf(path: Path) -> LoadedDocument:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError


    sections, empty = [], []
    try:
        reader = PdfReader(str(path))
        for index, page in enumerate(reader.pages, 1):
            text = page.extract_text() or ""
            if len(text.strip()) >= 20:
                sections.append(Section(text, f"page {index}"))
            else:
                empty.append(index)
    except PyPdfError as exc:                    # empty, truncated or not a PDF
        raise DamagedDocument(f"{path.name}: not a readable PDF ({exc})") from None
    title = date = author = ""
    try:
        info = reader.metadata or {}
        title = str(info.get("/Title") or "").strip()
        author = str(info.get("/Author") or "").strip()
        date = _iso_date(info.get("/CreationDate") or info.get("/ModDate"))
    except Exception as exc:
        logger.debug("PDF metadata not read: %s", exc)
    return LoadedDocument(sections, title, date, empty, author, "pypdf")


def _load_pdf_docling(path: Path) -> LoadedDocument | None:
    """Docling's reading of a PDF (layout model, tables): only when the package is installed; None on any failure."""
    try:
        from docling.document_converter import DocumentConverter

        markdown = DocumentConverter().convert(str(path)).document.export_to_markdown()
    except Exception as exc:
        logger.info("Docling could not read %s: %s", path, exc)
        return None
    sections = markdown_sections(markdown.splitlines(), "lines")
    return LoadedDocument(sections, extractor="docling") if sections else None


def load_pdf_document(path: Path) -> LoadedDocument:
    """Text pages of a PDF, the pages with no text layer (scans: OCR candidates), title and date of its metadata."""
    document = _load_pdf_pypdf(path)
    document.quality = text_quality(document)
    if document.quality != QUALITY_OK and importlib.util.find_spec("docling") is not None:
        better = _load_pdf_docling(path)
        if better is not None and better.chars > document.chars:
            better.title, better.date, better.author = document.title, document.date, document.author
            better.pages_without_text = document.pages_without_text
            return better
    return document
