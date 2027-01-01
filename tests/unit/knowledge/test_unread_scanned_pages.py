"""
The import report of a document whose scanned pages were not all read (engine/knowledge/index_build.py): "partially
read" with the number of pages left, never "indexed": the pages over knowledge.ocr_max_pages, the scans inside a PDF
that is mostly text, the pages the OCR failed on. A blank page is not a page left unread.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.knowledge import ocr as ocr_module
from tests.unit.knowledge.test_document_rag import fake_tesseract, make_index, run

pytest.importorskip("pypdf")
pytestmark = pytest.mark.skipif(not __import__("shutil").which("pdftoppm"), reason="pdftoppm (poppler) not installed")
WORDS = "Certificate of conformity for the electrical system of the flat"


def _scans(path, count: int):
    from PIL import Image

    pages = [Image.new("RGB", (600, 800), "white") for _ in range(count)]
    pages[0].save(path, save_all=True, append_images=pages[1:])
    return path


def _mixed(folder, text: int, scans: int, blank: int):
    """A PDF of `text` pages with a text layer, `scans` page images and `blank` empty pages."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    for number in range(text):
        page = writer.add_blank_page(600, 800)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        lines = "".join(f"(Page {number}, line {line}: how the garden irrigation works in detail) Tj T* " for line in range(12))
        stream.set_data(f"BT /F1 12 Tf 14 TL 40 700 Td {lines}ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    for page in PdfReader(str(_scans(folder.parent / "scans.pdf", scans))).pages:
        added = writer.add_page(page)
        shared = writer._add_object(added["/Resources"])              # an indirect object, as most producers write it
        added[NameObject("/Resources")] = shared
    for _ in range(blank):
        writer.add_blank_page(600, 800)[NameObject("/Resources")] = shared        # listed there, not drawn: still blank
    with (folder / "mixed.pdf").open("wb") as handle:
        writer.write(handle)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """An index with a Tesseract that reads WORDS on every page, and report(): (status, detail) of the one file."""
    folder = tmp_path / "papers"
    folder.mkdir()
    program = fake_tesseract(tmp_path, WORDS)
    ocr_module._LANGUAGES.clear()
    monkeypatch.setattr(ocr_module, "tesseract_program", lambda: program)

    def report(**options):
        index, _, _ = make_index(tmp_path, **{"ocr": "auto", **options})
        source = index.add_source(str(folder), None)
        run(index.index_source(source["id"]))
        found = index.import_report(source["id"], None)
        assert len(found["files"]) == 1 and sum(found["summary"].values()) == 1
        return found["files"][0]["status"], found["files"][0]["detail"]
    return SimpleNamespace(folder=folder, report=report)


def test_the_pages_over_the_limit_are_counted(desk):
    _scans(desk.folder / "scan.pdf", 5)
    status, detail = desk.report(ocr_max_pages=3)
    assert status == "partial" and "2 scanned or image-only pages not read" in detail


def test_a_scan_read_to_its_end_is_indexed(desk):
    _scans(desk.folder / "scan.pdf", 3)
    status, detail = desk.report(ocr_max_pages=3)
    assert status == "indexed" and "not read" not in detail


def test_the_scans_inside_a_text_pdf_are_counted_and_its_blank_pages_are_not(desk):
    _mixed(desk.folder, text=5, scans=2, blank=1)
    status, detail = desk.report()
    assert status == "partial" and "2 scanned or image-only pages not read" in detail


def test_a_text_pdf_with_blank_pages_is_indexed(desk):
    _mixed(desk.folder, text=4, scans=1, blank=2)
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    for number, page in enumerate(PdfReader(str(desk.folder / "mixed.pdf")).pages):
        if number != 4:                                       # without its scan: text and blank pages only
            writer.add_page(page)
    writer.write(str(desk.folder / "mixed.pdf"))
    assert desk.report()[0] == "indexed"


def test_a_page_the_ocr_failed_on_is_counted(desk, monkeypatch):
    _scans(desk.folder / "scan.pdf", 3)
    read = ocr_module.DocumentOcr._read_image
    seen = []

    async def failing(self, engine, image):
        seen.append(image)
        if len(seen) == 2:
            raise RuntimeError("tesseract: read error")
        return await read(self, engine, image)

    monkeypatch.setattr(ocr_module.DocumentOcr, "_read_image", failing)
    status, detail = desk.report()
    assert status == "partial" and "1 scanned or image-only pages not read" in detail


def test_a_scan_waiting_for_ocr_counts_only_the_pages_left(desk, monkeypatch):
    _scans(desk.folder / "scan.pdf", 4)
    monkeypatch.setattr(ocr_module, "tesseract_program", lambda: None)

    class Vision:
        async def _fast_vision_model_name(self):
            return "vision:4b"

        async def describe_path(self, path, prompt):
            return WORDS

    class Residency:
        turn_active = False

        async def fits_alongside(self, model):
            return True

    original = ocr_module.DocumentOcr.__init__

    def with_vision(self, choice, vision, residency, *args, **kwargs):
        original(self, choice, Vision(), Residency(), *args, **kwargs)

    monkeypatch.setattr(ocr_module.DocumentOcr, "__init__", with_vision)
    status, detail = desk.report(ocr_vision_pages_per_run=3)
    assert status == "partial" and "OCR pending for 1 pages" in detail
