"""
T22: Tesseract OCR through CarlEgid's document readers, on scanned-like pages made here (Pillow renders Italian and
English text with a real font at a scanner's resolution, adds speckle noise, a slight skew and blur; a 2-page PDF
holds the pages as images only, like a scanner's PDF):

  - the indexing OCR (engine/knowledge/ocr.py): an image, and the pages of a scanned PDF rendered by pdftoppm;
  - the loader marks every page of the scan as "without text" (what sends them to OCR while indexing);
  - the health agent's extract() (engine/formats/health/documents.py): an image, and the 2-page scan (it counted one
    page too many from pdftotext's form feeds, and pdftoppm's refusal of page 3 failed the whole document);
  - the history agent's page rendering + Tesseract reading of one chosen page.

Skipped with the reason when tesseract, its Italian / English data or pdftoppm are not installed.
"""

from __future__ import annotations

import asyncio
import random
import shutil
import subprocess
from pathlib import Path

import pytest

TESSERACT = shutil.which("tesseract")
PDFTOPPM = shutil.which("pdftoppm")
ITALIAN = ["Verbale della riunione del 3 marzo", "Perché la città è più bella d'estate,",
           "però il caffè costa già due euro."]
ENGLISH = ["Minutes of the meeting held on Monday", "The quick brown fox jumps over", "the lazy dog near the river bank."]

pytestmark = pytest.mark.skipif(TESSERACT is None, reason="Tesseract is not installed (tesseract-ocr)")


def _languages() -> set[str]:
    output = subprocess.run([TESSERACT, "--list-langs"], capture_output=True, text=True, timeout=60).stdout
    return {line.strip() for line in output.splitlines()[1:] if line.strip()}


def _need(*codes: str) -> None:
    missing = [code for code in codes if code not in _languages()]
    if missing:
        pytest.skip(f"Tesseract language data not installed: {', '.join(missing)} (tesseract-ocr-{missing[0]})")


def _font(size: int):
    from PIL import ImageFont

    found = shutil.which("fc-match") and subprocess.run(
        ["fc-match", "-f", "%{file}", "serif:lang=it"], capture_output=True, text=True, timeout=30).stdout.strip()
    if found and found.lower().endswith((".ttf", ".otf")):
        return ImageFont.truetype(found, size)
    return ImageFont.load_default(size=size)            # Pillow's own scalable font (FreeType)


def _scan(lines: list[str], seed: int):
    """A page as a scanner gives it: grey paper, dark text, speckles, a 0.6 degree skew, a little blur."""
    from PIL import Image, ImageDraw, ImageFilter

    page = Image.new("L", (1240, 420), 245)
    draw = ImageDraw.Draw(page)
    font = _font(42)
    for number, line in enumerate(lines):
        draw.text((90, 80 + 64 * number), line, font=font, fill=25)
    rnd = random.Random(seed)
    pixels = page.load()
    for _ in range(4000):
        pixels[rnd.randrange(page.width), rnd.randrange(page.height)] = rnd.choice((0, 255))
    return page.rotate(0.6, fillcolor=245, resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(0.6))


@pytest.fixture(scope="module")
def scans(tmp_path_factory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("scans")
    italian, english = _scan(ITALIAN, 1), _scan(ENGLISH, 2)
    italian.save(folder / "verbale.png", dpi=(150, 150))
    italian.save(folder / "scan.pdf", save_all=True, append_images=[english], resolution=150)
    return {"png": folder / "verbale.png", "pdf": folder / "scan.pdf"}


def _words(text: str) -> set[str]:
    return {word.strip(".,'").lower() for word in text.split() if len(word.strip(".,'")) > 2}


def _recall(expected: list[str], text: str) -> float:
    wanted = _words(" ".join(expected))
    return len(wanted & _words(text)) / len(wanted)


def test_indexing_ocr_reads_an_italian_scan_with_its_accents(scans):
    from engine.knowledge.ocr import OCR_DONE, DocumentOcr

    _need("ita")
    texts, status = asyncio.run(DocumentOcr("tesseract").read(scans["png"]))
    assert status == OCR_DONE and list(texts) == [1]
    assert _recall(ITALIAN, texts[1]) >= 0.9
    assert {"perché", "città", "caffè"} <= _words(texts[1])


@pytest.mark.skipif(PDFTOPPM is None, reason="pdftoppm (poppler-utils) is not installed")
def test_indexing_ocr_reads_every_page_of_a_scanned_pdf(scans):
    from engine.knowledge.loaders.documents import load_document_full
    from engine.knowledge.ocr import OCR_DONE, DocumentOcr

    _need("ita", "eng")
    assert load_document_full(scans["pdf"]).pages_without_text == [1, 2]
    texts, status = asyncio.run(DocumentOcr("tesseract").read(scans["pdf"], [1, 2]))
    assert status == OCR_DONE and sorted(texts) == [1, 2]
    assert _recall(ITALIAN, texts[1]) >= 0.9 and _recall(ENGLISH, texts[2]) >= 0.9


def test_health_extract_reads_an_image_of_a_report(scans):
    from engine.formats.health.documents import extract

    _need("ita")
    document = extract(scans["png"])
    assert document.ocr and document.tool == "tesseract OCR"
    assert _recall(ITALIAN, document.text) >= 0.9


@pytest.mark.skipif(PDFTOPPM is None or shutil.which("pdftotext") is None,
                    reason="poppler-utils (pdftoppm, pdftotext) is not installed")
def test_health_extract_reads_a_two_page_scan_without_asking_for_a_third_page(scans):
    from engine.formats.health.documents import extract

    _need("ita", "eng")
    document = extract(scans["pdf"])
    assert document.ocr and document.pages == 2
    assert _recall(ITALIAN, document.text) >= 0.9 and _recall(ENGLISH, document.text) >= 0.9


@pytest.mark.skipif(PDFTOPPM is None, reason="pdftoppm (poppler-utils) is not installed")
def test_history_reads_the_chosen_page_of_a_scan(scans, tmp_path):
    from engine.domains.humanities.history import documents

    _need("eng")
    images = asyncio.run(documents.page_images(scans["pdf"], [2], tmp_path))
    assert [page for page, _ in images] == [2]
    text = asyncio.run(documents.tesseract_read(TESSERACT, images[0][1], ["eng"]))
    assert _recall(ENGLISH, text) >= 0.9
    with pytest.raises(documents.DocumentError):
        asyncio.run(documents.page_images(scans["pdf"], [3], tmp_path))     # past the last page: a clear error
