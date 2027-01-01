"""
The text of a medical document (lab report, discharge letter, leaflet), extracted on this computer.

  PDF     `pdftotext -layout` (poppler) when installed: it keeps the columns of the result tables on one line, which
          is what engine/formats/health/labs.py reads; else pypdf's layout mode (in CarlEgid's environment); a PDF without a
          text layer (a scan) goes to OCR
  image   OCR: `pdftoppm` renders the scanned pages, `tesseract` reads them (Italian + English when installed)
  text    .txt / .md read as they are

Every program runs through engine/core/processes.run (Stop kills it). Nothing is sent anywhere: no vision model is
used for health documents (the model could be a remote one), only the local OCR program. The result says which tool
extracted the text, so the answer can name it.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

from engine.core.platform.program_paths import which

PDF_TIMEOUT_S = 120
OCR_TIMEOUT_S = 180
MAX_OCR_PAGES = 20
MIN_TEXT_CHARS = 40                       # less than this per document: no text layer (a scan)
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp")
TEXT_SUFFIXES = (".txt", ".md", ".text")


class DocumentError(ValueError):
    """The document could not be read (with the reason and, when a program is missing, how to install it)."""


@dataclass
class DocumentText:
    text: str
    tool: str                             # "pdftotext (poppler)", "pypdf", "tesseract OCR", "plain text"
    pages: int = 0
    ocr: bool = False


def _run(command: list[str], timeout: float) -> str:
    from engine.core.platform import processes

    completed = processes.run(command, capture_output=True, timeout=timeout)
    if completed.returncode != 0:
        raise DocumentError(f"{Path(command[0]).name} failed: {completed.stderr.decode('utf-8', 'replace')[-300:]}")
    return completed.stdout.decode("utf-8", "replace")


def _pdftotext(path: Path) -> str | None:
    program = which("pdftotext")
    if not program:
        return None
    return _run([str(program), "-layout", "-enc", "UTF-8", str(path), "-"], PDF_TIMEOUT_S)


def _pypdf(path: Path) -> tuple[str, int] | None:
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    reader = PdfReader(str(path), strict=False)
    pages = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text(extraction_mode="layout") or "")
        except TypeError:                              # an older pypdf without the layout mode
            pages.append(page.extract_text() or "")
    return "\n".join(pages), len(reader.pages)


def _tesseract_languages(program: str) -> list[str]:
    try:
        listed = _run([program, "--list-langs"], 30)
    except DocumentError:
        return []
    installed = {line.strip() for line in listed.splitlines()[1:] if line.strip()}
    return [code for code in ("ita", "eng") if code in installed]


def ocr_image(path: Path) -> str:
    program = which("tesseract")
    if not program:
        raise DocumentError("OCR needs Tesseract, which is not installed")
    command = [str(program), str(path), "stdout"]
    languages = _tesseract_languages(str(program))
    if languages:
        command += ["-l", "+".join(languages)]
    return _run(command, OCR_TIMEOUT_S)


def ocr_pdf(path: Path, pages: int) -> str:
    renderer = which("pdftoppm")
    if not renderer or not which("tesseract"):
        raise DocumentError("this PDF is a scan (no text layer): reading it needs OCR, i.e. Tesseract and poppler's "
                            "pdftoppm, which are not both installed")
    texts = []
    with tempfile.TemporaryDirectory(prefix="carlegid_health_ocr_") as folder:
        for page in range(1, min(max(pages, 1), MAX_OCR_PAGES) + 1):
            prefix = Path(folder) / f"page{page}"
            _run([str(renderer), "-r", "300", "-png", "-f", str(page), "-l", str(page), "-singlefile", str(path),
                  str(prefix)], OCR_TIMEOUT_S)
            image = prefix.with_suffix(".png")
            if image.is_file():
                texts.append(ocr_image(image))
    return "\n".join(texts)


def extract(path: Path, ocr: bool = True) -> DocumentText:
    """The text of a PDF, an image of a document or a text file (DocumentError when it cannot be read)."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in TEXT_SUFFIXES or suffix in (".csv", ".tsv"):
        return DocumentText(path.read_text(encoding="utf-8", errors="replace"), "plain text")
    if suffix in IMAGE_SUFFIXES:
        if not ocr:
            raise DocumentError("an image of a document needs OCR")
        return DocumentText(ocr_image(path), "tesseract OCR", 1, True)
    if suffix != ".pdf":
        raise DocumentError(f"{path.name}: not a PDF, an image or a text file")
    text, tool, pages = _pdftotext(path), "pdftotext (poppler)", 0
    if text is None:
        extracted = _pypdf(path)
        if extracted is None:
            raise DocumentError("no PDF reader available: install poppler (pdftotext) or pypdf")
        text, pages = extracted
        tool = "pypdf"
    else:
        # pdftotext ends EVERY page with a form feed: a scan of 2 pages is "\f\f" (counting one more page sent
        # pdftoppm past the last one, and its refusal failed the whole OCR)
        pages = max(1, text.count("\f") if text.endswith("\f") else text.count("\f") + 1)
    if len(text.strip()) >= MIN_TEXT_CHARS:
        return DocumentText(text, tool, pages)
    if not ocr:
        raise DocumentError(f"{path.name} has no text layer (a scan): OCR is needed")
    return DocumentText(ocr_pdf(path, pages), "tesseract OCR", pages, True)
