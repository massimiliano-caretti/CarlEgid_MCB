"""
Review round 10, engine/formats/legal_documents: a cleaned PDF is never "verified" when a page could not be fully interpreted,
hostile PDFs (a /Kids cycle in a name tree, damaged annotation rectangles, a huge ToUnicode bfrange, a `cs` without
operand) neither hang nor crash, a malformed .docx part is a DocxError (the tools' error path), and a redline .docx
carries its own author / title, not the python-docx template's.
"""

from __future__ import annotations

import zipfile

import pytest

from engine.formats.legal_documents import docx_revisions as dr
from engine.formats.legal_documents import pdf_redaction as pr
from engine.formats.legal_documents.pdf_content import MAX_TO_UNICODE, parse_to_unicode
from tests.support.samples.legaldocs_fixtures import make_pdf, make_plain_docx


def test_bfrange_flood_is_bounded():
    ranges = "".join(f"<{i:04X}00><{i:04X}FF><0041>\n" for i in range(0, 4000))
    data = f"beginbfrange\n{ranges}endbfrange".encode()
    mapping = parse_to_unicode(data)
    assert len(mapping) <= MAX_TO_UNICODE


def test_bfrange_destination_overflow_does_not_lose_the_map():
    mapping = parse_to_unicode(b"beginbfchar\n<01> <0042>\nendbfchar\nbeginbfrange\n<0100> <01FF> <FFFF>\nendbfrange")
    assert mapping[1] == "B" and 0x1FF in mapping


def test_name_tree_with_a_kids_cycle_terminates():
    class Node(dict):
        pass

    node = Node()
    node["/Kids"] = [node]
    assert pr._name_tree(node) == []


def test_damaged_annotation_rect_gives_no_box():
    assert pr._annotation_boxes({"/Rect": ["a", "b", "c", "d"]}) == []
    assert pr._annotation_boxes({"/QuadPoints": [1, 2, "x", 4, 5, 6, 7, 8]}) == []


def test_cs_without_operand_does_not_lose_the_page(tmp_path):
    content = b"cs\nBT /F1 12 Tf 72 700 Td (Mario Rossi secret) Tj ET\n"
    source = make_pdf(tmp_path / "cs.pdf", content, risky=False)
    report = pr.check_pdf(source)
    assert not report.truncated
    outcome = pr.clean_pdf(source, tmp_path / "out.pdf", terms=["Mario Rossi"])
    assert outcome.verified, outcome.checks


def test_unreadable_page_is_never_verified(tmp_path, monkeypatch):
    from engine.formats.legal_documents import pdf_content

    source = make_pdf(tmp_path / "brief.pdf", risky=False)
    original = pdf_content.Interpreter.scan_page

    def broken(self, page, number):
        raise RuntimeError("damaged content stream")

    monkeypatch.setattr(pdf_content.Interpreter, "scan_page", broken)
    outcome = pr.clean_pdf(source, tmp_path / "out.pdf", boxes=[{"page": 1, "rect": [100, 690, 200, 720]}])
    assert not outcome.verified
    assert any("could not be fully checked" in check for check in outcome.checks)
    assert any("may not have been redacted" in warning for warning in outcome.warnings)
    monkeypatch.setattr(pdf_content.Interpreter, "scan_page", original)


def test_failed_write_leaves_no_partial_file(tmp_path, monkeypatch):
    from pypdf import PdfWriter

    source = make_pdf(tmp_path / "brief.pdf", risky=False)

    def boom(self, stream):
        stream.write(b"%PDF-partial")
        raise OSError("disk full")

    monkeypatch.setattr(PdfWriter, "write", boom)
    with pytest.raises(OSError):
        pr.clean_pdf(source, tmp_path / "out" / "clean.pdf")
    assert not list((tmp_path / "out").iterdir())


def test_malformed_docx_part_is_a_docx_error(tmp_path):
    path = tmp_path / "broken.docx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<w:document><unclosed>")
    with pytest.raises(dr.DocxError):
        dr.DocxReport.read(path)


def test_redline_docx_properties_are_its_own(tmp_path):
    import docx

    old = make_plain_docx(tmp_path / "v1.docx", ["Payment within 30 days."])
    a, _ = dr.version_paragraphs(old)
    b, _ = dr.version_paragraphs(text="Payment within 60 days.")
    output = tmp_path / "redline.docx"
    dr.write_redline_docx(dr.redline(a, b), output, author="Studio Rossi", title="Contract v1 -> v2")
    properties = docx.Document(str(output)).core_properties
    assert properties.author == "Studio Rossi" and properties.last_modified_by == "Studio Rossi"
    assert properties.title == "Contract v1 -> v2"
    assert properties.created.year >= 2026
