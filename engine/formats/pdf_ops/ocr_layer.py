"""
A searchable text layer on scanned pages: the picture stays as it is, invisible text is laid over it (as a scanner's
"searchable PDF"), so the words can be found, selected and copied.

  pages_without_text(data, pages)   the pages (0-based) whose text layer is empty or nearly (MIN_TEXT_CHARS)
  overlay(data, layers)             pure: each {page: text-only PDF} merged onto its page, scaled to its crop box
                                    (a page's /Rotate is moved into its content first, so the layer lines up)
  languages()                       the Tesseract language packs installed
  searchable(data, pages, lang, force, work)
                                    renders each chosen page with pdftoppm (DPI), reads it with Tesseract into a
                                    text-only PDF page (-c textonly_pdf=1) and overlays it; both programs run in the
                                    document sandbox (no network, writes only in `work`, resource limits and a timeout:
                                    engine/formats/common/programs.run_program), several pages at once
OCR makes mistakes (a misread digit, a lost accent): the result says it is machine-read text, never a transcript.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.pdf_ops import PdfOpsError, open_pdf, page_ranges, to_bytes

DPI = 300
MIN_TEXT_CHARS = 20                    # fewer letters or digits than this: the page is taken for a scan
MAX_OCR_PAGES = 300
RENDER_TIMEOUT_S = 120
OCR_TIMEOUT_S = 300
INSTALL = {"pdftoppm": "poppler-utils (apt) / poppler (dnf, pacman, brew)",
           "tesseract": "tesseract-ocr (apt) / tesseract (dnf, pacman, brew)"}


@dataclass
class OcrReport:
    data: bytes | None = None
    done: list[int] = field(default_factory=list)            # pages (from 1) that got a text layer
    had_text: list[int] = field(default_factory=list)        # pages left alone: they already have text
    no_words: list[int] = field(default_factory=list)        # pages where Tesseract found nothing to read
    language: str = ""


# --------------------------------------------------------------------------- #
# Pure parts
# --------------------------------------------------------------------------- #

def _letters(text: str) -> int:
    return sum(char.isalnum() for char in text or "")


def pages_without_text(data: bytes, pages=None) -> list[int]:
    reader = open_pdf(data)
    chosen = page_ranges(pages or "", len(reader.pages))
    return [index for index in chosen if _letters(reader.pages[index].extract_text() or "") < MIN_TEXT_CHARS]


def overlay(data: bytes, layers: dict[int, bytes]) -> bytes:
    """The PDF with each text-only layer page laid over its page (0-based index -> the layer PDF's bytes)."""
    from pypdf import PdfWriter, Transformation

    writer = PdfWriter(clone_from=open_pdf(data))
    for index, layer_data in sorted(layers.items()):
        page = writer.pages[index]
        if page.rotation % 360:
            page.transfer_rotation_to_content()       # the layer is read from the page as displayed
        layer = open_pdf(layer_data, f"the text layer of page {index + 1}").pages[0]
        box, size = page.cropbox, layer.mediabox
        scale_x = float(box.width) / float(size.width)
        scale_y = float(box.height) / float(size.height)
        transform = (Transformation().translate(-float(size.left), -float(size.bottom)).scale(scale_x, scale_y)
                     .translate(float(box.left), float(box.bottom)))
        page.merge_transformed_page(layer, transform, over=True)
    return to_bytes(writer)


# --------------------------------------------------------------------------- #
# The programs (sandboxed)
# --------------------------------------------------------------------------- #

def _program(name: str) -> str:
    from engine.core.platform.program_paths import which

    found = which(name)
    if not found:
        raise PdfOpsError(f"{name} is not installed on this computer: install {INSTALL[name]}, then try again")
    return found


def languages(work: Path) -> list[str]:
    from engine.formats.common.programs import run_program

    output = run_program([_program("tesseract"), "--list-langs"], work, timeout_s=30)
    return [line.strip() for line in output.splitlines()[1:] if line.strip() and " " not in line.strip()]


def _check_language(lang: str, work: Path) -> str:
    wanted = [part.strip() for part in str(lang or "eng").split("+") if part.strip()]
    installed = languages(work)
    missing = [part for part in wanted if part not in installed]
    if missing:
        raise PdfOpsError(f"Tesseract has no language data for {', '.join(missing)} (installed: "
                          f"{', '.join(name for name in installed if name != 'osd') or 'none'}): install "
                          f"tesseract-ocr-{missing[0]} (apt) or the {missing[0]} traineddata, then try again")
    return "+".join(wanted)


def _read_page(index: int, lang: str, work: Path, renderer: str, reader_program: str) -> tuple[int, bytes, bool]:
    """(index, the text-only PDF of the page, whether Tesseract found words)."""
    from engine.formats.common.programs import ConversionFailed, run_program

    image = f"p{index + 1}"
    try:
        run_program([renderer, "-r", str(DPI), "-f", str(index + 1), "-l", str(index + 1), "-png", "-singlefile",
                     "in.pdf", image], work, timeout_s=RENDER_TIMEOUT_S)
        run_program([reader_program, f"{image}.png", f"layer{index + 1}", "-l", lang, "--dpi", str(DPI),
                     "-c", "textonly_pdf=1", "pdf"], work, timeout_s=OCR_TIMEOUT_S,
                    extra_env={"OMP_THREAD_LIMIT": "1"})
    except ConversionFailed as error:
        raise PdfOpsError(f"page {index + 1}: {error}") from None
    layer = (work / f"layer{index + 1}.pdf").read_bytes()
    words = _letters(open_pdf(layer, "the text layer").pages[0].extract_text() or "") > 0
    (work / f"{image}.png").unlink(missing_ok=True)       # a 300 dpi page is ~25 MB: never kept
    return index, layer, words


def searchable(data: bytes, work: Path, pages=None, lang: str = "eng", force: bool = False) -> OcrReport:
    """The PDF with a text layer on its scanned pages (`force`: on every chosen page)."""
    reader = open_pdf(data)
    chosen = page_ranges(pages or "", len(reader.pages))
    empty = set(pages_without_text(data, pages))
    todo = chosen if force else [index for index in chosen if index in empty]
    report = OcrReport(had_text=[index + 1 for index in chosen if index not in empty and not force])
    if not todo:
        return report
    if len(todo) > MAX_OCR_PAGES:
        raise PdfOpsError(f"{len(todo)} pages to read: at most {MAX_OCR_PAGES} at a time (give pages)")
    renderer, reader_program = _program("pdftoppm"), _program("tesseract")
    work.mkdir(parents=True, exist_ok=True)
    report.language = _check_language(lang, work)
    (work / "in.pdf").write_bytes(data)
    workers = max(1, min(4, (os.cpu_count() or 2) // 2, len(todo)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda index: _read_page(index, report.language, work, renderer, reader_program),
                                todo))
    layers = {}
    for index, layer, words in results:
        if words:
            layers[index] = layer
            report.done.append(index + 1)
        else:
            report.no_words.append(index + 1)
    if layers:
        report.data = overlay(data, layers)
    return report
