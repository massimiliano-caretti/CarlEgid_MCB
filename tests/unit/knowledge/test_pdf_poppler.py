"""
FEAT-22: the hard-PDF extractor (engine/knowledge/loaders/documents/pdf.py): Poppler's pdftotext in a bubblewrap
sandbox (only the PDF visible, no network, the seccomp filter), chosen by knowledge.pdf_extractor. A two-column page
whose text is drawn line by line across the columns: pypdf reads it interleaved, pdftotext column by column; auto
keeps pypdf for a good text layer; pypdf alone never runs Poppler. Skipped without pdftotext or a working bubblewrap.
"""

from __future__ import annotations

import shutil

import pytest

from engine.knowledge.loaders.documents import pdf
from engine.sandbox.core.detection import bwrap_works

LEFT = ["Alpha column begins here", "alpha line two continues", "alpha line three ends"]
RIGHT = ["Beta column starts there", "beta line two goes on", "beta line three stops"]


def _two_columns(path):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    page = writer.add_blank_page(612, 792)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject(
        {NameObject("/F1"): writer._add_object(font)})})
    lines = []
    for index, (left, right) in enumerate(zip(LEFT, RIGHT)):                 # across the columns, line by line
        y = 700 - index * 14                                                   # one paragraph per column
        lines += [f"BT /F1 11 Tf 50 {y} Td ({left}) Tj ET", f"BT /F1 11 Tf 330 {y} Td ({right}) Tj ET"]
    stream = DecodedStreamObject()
    stream.set_data("\n".join(lines).encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    with open(path, "wb") as handle:
        writer.write(handle)
    return path


def _order(text: str) -> list[str]:
    found = [(text.find(line), line) for line in LEFT + RIGHT]
    return [line for at, line in sorted(found) if at >= 0]


@pytest.mark.skipif(shutil.which("pdftotext") is None, reason="Poppler's pdftotext is not installed")
def test_pdftotext_reads_the_columns_in_order_inside_a_sandbox(tmp_path, monkeypatch):
    if not bwrap_works():
        pytest.skip("bubblewrap cannot create namespaces here")
    path = _two_columns(tmp_path / "columns.pdf")
    command = pdf.poppler_command(shutil.which("pdftotext"), path)
    assert "--unshare-all" in command and f"{path.resolve()}" in command and "/in.pdf" in command
    monkeypatch.setattr(pdf, "_choice", lambda: "pdftotext")
    poppler = pdf.load_pdf_document(path)
    assert poppler.extractor == "pdftotext" and _order(poppler.sections[0].text) == LEFT + RIGHT
    monkeypatch.setattr(pdf, "_choice", lambda: "pypdf")
    plain = pdf.load_pdf_document(path)
    assert plain.extractor == "pypdf" and _order(plain.sections[0].text) != LEFT + RIGHT      # interleaved
    monkeypatch.setattr(pdf, "_choice", lambda: "auto")
    assert pdf.load_pdf_document(path).extractor == "pypdf"                                  # a good text layer


def test_pypdf_alone_never_runs_poppler(tmp_path, monkeypatch):
    path = _two_columns(tmp_path / "columns.pdf")
    monkeypatch.setattr(pdf, "_choice", lambda: "pypdf")
    monkeypatch.setattr(pdf, "_load_pdf_poppler", lambda path: (_ for _ in ()).throw(AssertionError("ran")))
    assert pdf.load_pdf_document(path).extractor == "pypdf"
