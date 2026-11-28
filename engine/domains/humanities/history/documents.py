"""
Old documents: text out of scans of manuscripts and archive papers, and out of the OCR files of digital libraries.

Engines (detected, never installed; the result always says which one read the page):
  tesseract  printed text, through the same program and helpers as the indexing OCR (engine/knowledge/ocr.py);
             historical language packs when installed (lat = Latin, grc = ancient Greek, ita_old, frk / deu_latf =
             Fraktur ...): a requested pack that is missing is reported with its install command, never ignored
  kraken     handwriting (HTR) with a recognition model the user chose (history.kraken_model, a .mlmodel file:
             Kraken has no built-in model); Linux and macOS only
PDF pages are rendered with pdftoppm first (the same helper as the indexing OCR).

ALTO XML (<String CONTENT="...">, lines <TextLine>) and PAGE XML (<TextLine><TextEquiv><Unicode>) are read into
plain text with their line order, through the safe XML parser (no entities, bounded size).
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from engine.domains.humanities.history.gedcom import GedcomError, parse_xml
from engine.core.platform.processes import communicate

KRAKEN_TIMEOUT_S = 600
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".jp2"}
LANGUAGE_PACKAGES = {"lat": "Latin", "grc": "ancient Greek", "ita_old": "old Italian", "frk": "Fraktur",
                     "deu_latf": "German Fraktur", "enm": "Middle English", "frm": "Middle French",
                     "spa_old": "old Spanish", "ita": "Italian", "eng": "English"}


class DocumentError(ValueError):
    """The document cannot be read (the text says why)."""


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def ocr_xml_text(data: bytes) -> tuple[str, str]:
    """(format, text) of an ALTO or PAGE XML file."""
    try:
        root = parse_xml(data, "OCR XML")
    except GedcomError as exc:
        raise DocumentError(str(exc)) from exc
    kind = _local(root.tag).lower()
    lines: list[str] = []
    if kind == "alto":
        for line in (n for n in root.iter() if _local(n.tag) == "TextLine"):
            words = [n.get("CONTENT", "") for n in line if _local(n.tag) == "String"]
            hyphen = any(_local(n.tag) == "HYP" for n in line)
            lines.append(" ".join(w for w in words if w) + ("-" if hyphen else ""))
        return "ALTO", "\n".join(lines).strip()
    if kind == "pcgts":
        for line in (n for n in root.iter() if _local(n.tag) == "TextLine"):
            equiv = next((n for n in line if _local(n.tag) == "TextEquiv"), None)
            unicode_node = next((n for n in equiv if _local(n.tag) == "Unicode"), None) if equiv is not None else None
            if unicode_node is not None and unicode_node.text:
                lines.append(unicode_node.text.strip())
            else:                                              # words only
                words = []
                for word in (n for n in line if _local(n.tag) == "Word"):
                    for node in word.iter():
                        if _local(node.tag) == "Unicode" and node.text:
                            words.append(node.text.strip())
                            break
                lines.append(" ".join(words))
        return "PAGE", "\n".join(lines).strip()
    raise DocumentError(f"not ALTO or PAGE XML (root element <{_local(root.tag)}>)")


async def page_images(path: Path, pages: list[int], folder: Path) -> list[tuple[int, Path]]:
    """The images to read: the file itself, or the requested pages of a PDF (1-based) rendered as PNG."""
    from engine.knowledge.ocr import render_pdf_page

    if path.suffix.lower() in IMAGE_SUFFIXES:
        return [(1, path)]
    if path.suffix.lower() != ".pdf":
        raise DocumentError(f"not an image or a PDF: {path.name}")
    result = []
    for page in pages or [1]:
        image = await render_pdf_page(path, page, folder)
        if image is None:
            raise DocumentError("the PDF page could not be rendered (pdftoppm missing or the page does not exist)")
        result.append((page, image))
    return result


async def tesseract_read(program: str, image: Path, languages: list[str]) -> str:
    from engine.knowledge.ocr import tesseract_image

    return await tesseract_image(program, image, languages)


async def installed_languages(program: str) -> list[str]:
    """Every installed Tesseract language pack (not only the indexing's first ones)."""
    try:
        process = await asyncio.create_subprocess_exec(program, "--list-langs", stdout=asyncio.subprocess.PIPE,
                                                       stderr=asyncio.subprocess.STDOUT)
        output, _ = await communicate(process, timeout=30)
    except (OSError, asyncio.TimeoutError):
        return []
    return [line.strip() for line in output.decode("utf-8", "replace").splitlines()[1:]
            if line.strip() and " " not in line.strip()]


async def kraken_read(program: str, image: Path, model: Path) -> str:
    """Kraken baseline segmentation + recognition with the user's model; the text of the page."""
    with tempfile.TemporaryDirectory(prefix="carlegid-kraken-") as folder:
        out = Path(folder) / "page.txt"
        process = await asyncio.create_subprocess_exec(
            program, "-i", str(image), str(out), "segment", "-bl", "ocr", "-m", str(model),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
        try:
            _, errors = await communicate(process, timeout=KRAKEN_TIMEOUT_S)   # killed on the limit and on a Stop
        except asyncio.TimeoutError:
            raise DocumentError(f"Kraken did not finish within {KRAKEN_TIMEOUT_S} s") from None
        if process.returncode != 0 or not out.exists():
            raise DocumentError("Kraken failed: " + errors.decode("utf-8", "replace")[-400:])
        return out.read_text(encoding="utf-8", errors="replace").strip()
