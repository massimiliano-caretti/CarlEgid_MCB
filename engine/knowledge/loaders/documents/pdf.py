"""
PDF documents: pypdf; for a poor text layer Docling when installed, else Poppler's pdftotext (FEAT-22: the reading
order of a hard PDF rebuilt, column by column), run in a bubblewrap sandbox with no network, no home and
only the PDF itself visible (a PDF may come from anyone). knowledge.pdf_extractor chooses: auto | pypdf | pdftotext
| docling | granite_docling.

Granite-Docling v2 (engine/knowledge/granite_docling.py, off by default): granite_docling reads every page (up to
knowledge.ocr_max_pages) from its image, rendered by pdftoppm in the same sandbox; auto with knowledge.granite_docling
on reads only the pages whose text layer is poor or absent. Tables stay Markdown tables, one section per page. When
it cannot run, the pages it did not read keep today's path (logged once).
"""

from __future__ import annotations

import importlib.util
import re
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


MIN_SCAN_PIXELS = 500 * 500          # the images of a page under this are a logo or a rule, not a page's picture
_DRAWN = re.compile(rb"(/[^\s/<>\[\]()]+)\s+Do\b")


def _image_pixels(resources, content: bytes, depth: int = 0) -> int:
    """The pixels of the images `content` draws, those inside its forms too (a scan may be cut into strips). The names
    in the resources alone say nothing: a producer may give every page the same ones."""
    total, drawn = 0, set(_DRAWN.findall(content))
    listed = resources["/XObject"] if "/XObject" in resources else {}
    for name in listed:
        if name.encode("latin-1", "replace") not in drawn:
            continue
        found = listed[name]                                     # [] follows an indirect object, .get() does not
        if found["/Subtype"] == "/Image":
            total += int(found["/Width"]) * int(found["/Height"])
        elif found["/Subtype"] == "/Form" and "/Resources" in found and depth < 3:
            total += _image_pixels(found["/Resources"], found.get_data(), depth + 1)
    return total


def _page_pixels(page) -> int:
    contents = page.get_contents()                               # an empty dictionary to `if`: compared with None
    return _image_pixels(page["/Resources"], contents.get_data()) if contents is not None and "/Resources" in page else 0


def pages_with_images(path: Path, pages: list[int]) -> list[int]:
    """Which of these pages (1-based) of a PDF hold a picture the size of a page: a scan or a figure, not a blank
    page. The images themselves are never decoded."""
    from pypdf import PdfReader

    try:
        found = PdfReader(str(path)).pages
        return [page for page in pages if _page_pixels(found[page - 1]) >= MIN_SCAN_PIXELS]
    except Exception as exc:                     # a damaged PDF: its text pages were read all the same
        logger.info("Pages of %s not checked for scans: %s", path, exc)
        return []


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


def poppler_command(pdftotext: str, path: Path, arguments: list[str] | None = None) -> list[str] | None:
    """pdftotext (or another Poppler program with its `arguments`, the PDF being /in.pdf) inside bubblewrap: the
    system's programs read-only, the PDF alone at /in.pdf, no network, no home, the seccomp filter (SEC-3); None
    without a working bubblewrap (a PDF from anyone is never parsed unconfined)."""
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
            "--new-session", "--clearenv", "--setenv", "PATH", "/usr/bin", pdftotext,
            *(arguments if arguments is not None else ["-enc", "UTF-8", "-q", "/in.pdf", "-"])]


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


GRANITE = "granite_docling"
GRANITE_DPI = "144"                  # the model card's resolution for PDF pages
POOR_PAGE_CHARS = 200                # a page with less text than this has a poor text layer (SPARSE_CHARS_PER_UNIT)


def _max_pages() -> int:
    try:
        from engine.core.settings import get_settings

        return max(1, int(getattr(get_settings().knowledge, "ocr_max_pages", 50) or 50))
    except Exception:
        return 50


def render_page_png(path: Path, page: int) -> bytes | None:
    """One page as a PNG from pdftoppm in the sandbox (its standard output); None when it cannot be rendered."""
    pdftoppm = shutil.which("pdftoppm")
    command = poppler_command(pdftoppm, path, ["-r", GRANITE_DPI, "-png", "-f", str(page), "-l", str(page),
                                                "-singlefile", "/in.pdf"]) if pdftoppm else None
    if command is None:
        return None
    try:
        done = subprocess.run(command, capture_output=True, timeout=POPPLER_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.info("pdftoppm could not render page %d of %s: %s", page, path, exc)
        return None
    return done.stdout if done.returncode == 0 and done.stdout.startswith(b"\x89PNG") else None


def _page_number(section: Section) -> int:
    parts = section.location.split()
    return int(parts[1]) if len(parts) > 1 and parts[0] == "page" and parts[1].isdigit() else 0


def _load_pdf_granite(path: Path, document: LoadedDocument, every: bool) -> LoadedDocument | None:
    """
    The pypdf reading with pages read again by Granite-Docling: every page (`every`), else only those whose text
    layer is absent or poor; at most knowledge.ocr_max_pages. None when it read no page (cannot run: logged once).
    A stopped chat turn or a cancelled indexing (both read this PDF in a thread, inside a ProcessScope) ends the
    reading at the next page (ProcessCancelled): the pages left, minutes each on the CPU, are not read for nobody.
    """
    import tempfile

    from engine.core.platform import processes
    from engine.knowledge import granite_docling

    by_page = {_page_number(section): section for section in document.sections}
    pages = sorted((set(by_page) | set(document.pages_without_text)) - {0})
    wanted = [page for page in pages
              if every or page not in by_page or len(by_page[page].text.strip()) < POOR_PAGE_CHARS]
    wanted = wanted[: _max_pages()]
    worker = granite_docling.worker_for() if wanted else None
    if worker is None:
        return None
    read: dict[int, str] = {}
    with tempfile.TemporaryDirectory(prefix="carlegid-granite-") as folder:
        for page in wanted:
            processes.check_cancelled()
            image = render_page_png(path, page)
            if image is None:
                granite_docling.log_once("pdftoppm could not render the pages in its sandbox")
                break
            target = Path(folder) / f"page{page}.png"
            target.write_bytes(image)
            try:
                markdown = worker.page_markdown(target)
            except granite_docling.GraniteDoclingError as exc:
                granite_docling.log_once(str(exc))
                break                                  # the remaining pages keep today's path
            old = by_page.get(page)
            if len(markdown.strip()) >= MIN_PAGE_CHARS and (every or old is None or len(markdown) > len(old.text)):
                read[page] = markdown.strip()
    if not read:
        return None
    sections = [Section(read[page], f"page {page}") if page in read else by_page[page]
                for page in pages if page in read or page in by_page]
    better = LoadedDocument(sections, document.title, document.date,
                            [page for page in document.pages_without_text if page not in read], document.author,
                            "granite_docling")
    better.quality = text_quality(better)
    return better


def load_pdf_document(path: Path) -> LoadedDocument:
    """Text pages of a PDF, the pages with no text layer (scans: OCR candidates), title and date of its metadata."""
    document = _load_pdf_pypdf(path)
    document.quality = text_quality(document)
    choice = _choice()
    if choice == "pypdf":
        return document
    if choice == GRANITE or (choice == "auto" and _granite_enabled()):
        better = _load_pdf_granite(path, document, every=choice == GRANITE)
        if better is not None and (choice == GRANITE or better.quality == QUALITY_OK):
            return better
        document = better or document              # still poor (or not read): today's path goes on from here
        choice = "auto"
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


def _granite_enabled() -> bool:
    from engine.knowledge import granite_docling

    return granite_docling.enabled()
