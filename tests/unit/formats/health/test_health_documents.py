"""
engine/formats/health/documents.py (L5.3c): the text of a medical document with every program faked (no poppler,
no Tesseract run): plain text files, pdftotext with its page count, the pypdf fallback, a scan sent to OCR (pages
rendered by pdftoppm, Tesseract with the installed Italian / English languages), OCR off, a failing program, and
the messages when a reader or OCR is missing.
"""

from __future__ import annotations

import subprocess
import sys
import types
from pathlib import Path

import pytest

from engine.formats.health import documents as D

LAB_TEXT = "Emoglobina   13.5 g/dL   12.0 - 16.0\nGlucosio   92 mg/dL   70 - 100\n"


class Programs:
    """Fake installed programs: which() answers from `installed`, processes.run() from `answers` (by program)."""

    def __init__(self, monkeypatch, installed=(), answers=None):
        from engine.core.platform import processes

        self.installed = set(installed)
        self.answers = answers or {}
        self.commands: list[list[str]] = []
        monkeypatch.setattr(D, "which", lambda name: f"/usr/bin/{name}" if name in self.installed else None)
        monkeypatch.setattr(processes, "run", self.run)

    def run(self, command, capture_output=True, timeout=None):
        self.commands.append(command)
        answer = self.answers[Path(command[0]).name]
        code, out, err = answer(command) if callable(answer) else answer
        return subprocess.CompletedProcess(command, code, out.encode(), err.encode())


def _no_pypdf(monkeypatch):
    monkeypatch.setitem(sys.modules, "pypdf", None)                      # "import pypdf" raises ImportError


def test_text_and_tables_are_read_as_they_are(tmp_path):
    for name in ("report.txt", "notes.md", "values.csv"):
        (tmp_path / name).write_text(LAB_TEXT, encoding="utf-8")
        result = D.extract(tmp_path / name)
        assert result.text == LAB_TEXT and result.tool == "plain text" and not result.ocr


def test_unknown_suffix_is_refused(tmp_path):
    with pytest.raises(D.DocumentError, match="not a PDF, an image or a text file"):
        D.extract(tmp_path / "scan.docx")


def test_pdftotext_keeps_the_layout_and_counts_the_pages(tmp_path, monkeypatch):
    programs = Programs(monkeypatch, {"pdftotext"}, {"pdftotext": (0, LAB_TEXT + "\f" + LAB_TEXT, "")})
    result = D.extract(tmp_path / "labs.pdf")
    assert result.tool == "pdftotext (poppler)" and result.pages == 2 and "Glucosio" in result.text
    assert programs.commands == [["/usr/bin/pdftotext", "-layout", "-enc", "UTF-8", str(tmp_path / "labs.pdf"), "-"]]


def test_a_failing_program_names_itself_and_its_error(tmp_path, monkeypatch):
    Programs(monkeypatch, {"pdftotext"}, {"pdftotext": (1, "", "Syntax Error: broken xref table")})
    with pytest.raises(D.DocumentError, match="pdftotext failed: Syntax Error: broken xref table"):
        D.extract(tmp_path / "labs.pdf")


def test_pypdf_when_poppler_is_missing(tmp_path, monkeypatch):
    Programs(monkeypatch)

    class Page:
        def __init__(self, text, layout=True):
            self.text, self.layout = text, layout

        def extract_text(self, **kwargs):
            if kwargs and not self.layout:
                raise TypeError("no extraction_mode")                    # an older pypdf
            return self.text

    class Reader:
        def __init__(self, path, strict=True):
            assert strict is False
            self.pages = [Page(LAB_TEXT), Page(None, layout=False)]

    monkeypatch.setitem(sys.modules, "pypdf", types.SimpleNamespace(PdfReader=Reader))
    result = D.extract(tmp_path / "labs.pdf")
    assert result.tool == "pypdf" and result.pages == 2 and result.text == LAB_TEXT + "\n"


def test_no_pdf_reader_at_all(tmp_path, monkeypatch):
    Programs(monkeypatch)
    _no_pypdf(monkeypatch)
    with pytest.raises(D.DocumentError, match="no PDF reader available"):
        D.extract(tmp_path / "labs.pdf")


def test_a_scan_without_ocr_is_refused(tmp_path, monkeypatch):
    Programs(monkeypatch, {"pdftotext"}, {"pdftotext": (0, "  \f ", "")})
    with pytest.raises(D.DocumentError, match="has no text layer"):
        D.extract(tmp_path / "scan.pdf", ocr=False)


def test_a_scan_goes_to_ocr_page_by_page(tmp_path, monkeypatch):
    def render(command):
        prefix = Path(command[-1])
        if command[command.index("-f") + 1] == "1":                     # page 2 renders nothing
            prefix.with_suffix(".png").write_bytes(b"png")
        return 0, "", ""

    def tesseract(command):
        if command[1] == "--list-langs":
            return 0, "List of available languages (3):\neng\nosd\nita\n", ""
        return 0, f"text of {Path(command[1]).name}", ""

    programs = Programs(monkeypatch, {"pdftotext", "pdftoppm", "tesseract"},
                        {"pdftotext": (0, "\f\f", ""), "pdftoppm": render, "tesseract": tesseract})
    result = D.extract(tmp_path / "scan.pdf")
    assert result.ocr and result.tool == "tesseract OCR" and result.pages == 2 and result.text == "text of page1.png"
    reads = [c for c in programs.commands if Path(c[0]).name == "tesseract" and c[1] != "--list-langs"]
    assert reads[0][-2:] == ["-l", "ita+eng"] and reads[0][2] == "stdout"


def test_a_one_page_scan_renders_only_its_page(tmp_path, monkeypatch):
    """pdftotext ends every page with a form feed: "\\f" is ONE page (pdftoppm refuses a page past the last one)."""
    def render(command):
        if command[command.index("-f") + 1] != "1":
            return 99, "", "Wrong page range given"
        Path(command[-1]).with_suffix(".png").write_bytes(b"png")
        return 0, "", ""

    programs = Programs(monkeypatch, {"pdftotext", "pdftoppm", "tesseract"},
                        {"pdftotext": (0, "\f", ""), "pdftoppm": render, "tesseract": (0, "the page", "")})
    result = D.extract(tmp_path / "scan.pdf")
    assert result.pages == 1 and result.text == "the page"
    assert len([c for c in programs.commands if Path(c[0]).name == "pdftoppm"]) == 1


def test_ocr_of_a_scan_needs_both_programs(tmp_path, monkeypatch):
    Programs(monkeypatch, {"pdftotext", "pdftoppm"}, {"pdftotext": (0, "", "")})
    with pytest.raises(D.DocumentError, match="Tesseract and poppler's pdftoppm"):
        D.extract(tmp_path / "scan.pdf")


def test_ocr_pages_are_capped(tmp_path, monkeypatch):
    rendered = []
    programs = Programs(monkeypatch, {"pdftoppm", "tesseract"}, {"pdftoppm": lambda c: rendered.append(c) or (0, "", "")})
    assert D.ocr_pdf(tmp_path / "long.pdf", 500) == "" and len(rendered) == D.MAX_OCR_PAGES
    assert not [c for c in programs.commands if Path(c[0]).name == "tesseract"]
    rendered.clear()
    D.ocr_pdf(tmp_path / "unknown.pdf", 0)                              # unknown page count: at least the first
    assert len(rendered) == 1


def test_images_need_ocr_and_tesseract(tmp_path, monkeypatch):
    with pytest.raises(D.DocumentError, match="needs OCR"):
        D.extract(tmp_path / "photo.JPG", ocr=False)
    Programs(monkeypatch)
    with pytest.raises(D.DocumentError, match="Tesseract, which is not installed"):
        D.extract(tmp_path / "photo.png")


def test_image_ocr_without_language_packs(tmp_path, monkeypatch):
    def tesseract(command):
        if command[1] == "--list-langs":
            return 1, "", "no tessdata"
        return 0, "Referto", ""

    programs = Programs(monkeypatch, {"tesseract"}, {"tesseract": tesseract})
    result = D.extract(tmp_path / "photo.png")
    assert result.text == "Referto" and result.ocr and result.pages == 1
    assert programs.commands[-1] == ["/usr/bin/tesseract", str(tmp_path / "photo.png"), "stdout"]
