"""
PDF documents: pypdf; for a poor text layer Docling when installed, else Poppler's pdftotext (FEAT-22: the reading
order of a hard PDF rebuilt, column by column), run in a bubblewrap sandbox with no network, no home and
only the PDF itself visible (a PDF may come from anyone). knowledge.pdf_extractor chooses: auto | pypdf | pdftotext
| docling.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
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


POPPLER_TIMEOUT_S = 120
MIN_PAGE_CHARS = 20


def poppler_command(pdftotext: str, path: Path) -> list[str] | None:
    """pdftotext inside bubblewrap: the system's programs read-only, the PDF alone at /in.pdf, no network, no home,
    the seccomp filter (SEC-3); None without a working bubblewrap (a PDF from anyone is never parsed unconfined)."""
    from engine.sandbox.core import seccomp
    from engine.sandbox.core.detection import bwrap_path, bwrap_works

    if not bwrap_works():
        return None
    binds = ["--ro-bind", "/usr", "/usr"]
    for name in ("lib", "lib64", "bin", "sbin"):
        link = Path("/") / name
        if link.is_symlink():
            binds += ["--symlink", str(link.readlink()), str(link)]
        elif link.is_dir():
            binds += ["--ro-bind", str(link), str(link)]
    return [str(seccomp.launcher(bwrap_path())), *binds, "--ro-bind", str(Path(path).resolve()), "/in.pdf",
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--unshare-all", "--die-with-parent",
            "--new-session", "--clearenv", "--setenv", "PATH", "/usr/bin", pdftotext, "-enc", "UTF-8",
            "-q", "/in.pdf", "-"]


def _load_pdf_poppler(path: Path) -> LoadedDocument | None:
    """Poppler's reading order (columns one after the other), one section per page (form feeds); None when it is
    missing or fails."""
    pdftotext = shutil.which("pdftotext")
    command = poppler_command(pdftotext, path) if pdftotext else None
    if command is None:
        return None
    try:
        done = subprocess.run(command, capture_output=True, timeout=POPPLER_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.info("pdftotext could not read %s: %s", path, exc)
        return None
    if done.returncode != 0:
        logger.info("pdftotext could not read %s (exit %s)", path, done.returncode)
        return None
    sections, empty = [], []
    for index, page in enumerate(done.stdout.decode("utf-8", errors="replace").split("\f"), 1):
        if len(page.strip()) >= MIN_PAGE_CHARS:
            sections.append(Section(page.rstrip(), f"page {index}"))
        elif page.strip() or index == 1:
            empty.append(index)
    return LoadedDocument(sections, pages_without_text=empty, extractor="pdftotext") if sections else None


def _choice() -> str:
    try:
        from engine.core.settings import get_settings

        return str(getattr(get_settings().knowledge, "pdf_extractor", "auto") or "auto")
    except Exception:                                        # no readable configuration: the default
        return "auto"


def _keep_metadata(better: LoadedDocument, document: LoadedDocument) -> LoadedDocument:
    better.title, better.date, better.author = document.title, document.date, document.author
    if not better.pages_without_text:
        better.pages_without_text = document.pages_without_text
    better.quality = text_quality(better)
    return better


def load_pdf_document(path: Path) -> LoadedDocument:
    """Text pages of a PDF, the pages with no text layer (scans: OCR candidates), title and date of its metadata."""
    document = _load_pdf_pypdf(path)
    document.quality = text_quality(document)
    choice = _choice()
    if choice == "pypdf":
        return document
    docling = importlib.util.find_spec("docling") is not None
    if choice == "docling" or (choice == "auto" and docling and document.quality != QUALITY_OK):
        better = _load_pdf_docling(path) if docling else None
        if better is not None and (choice == "docling" or better.chars > document.chars):
            return _keep_metadata(better, document)
    if choice == "pdftotext" or (choice == "auto" and document.quality != QUALITY_OK):
        better = _load_pdf_poppler(path)
        if better is not None and (choice == "pdftotext" or better.chars > document.chars):
            return _keep_metadata(better, document)
    return document
