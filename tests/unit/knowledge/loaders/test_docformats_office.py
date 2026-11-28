"""
Document formats, office group: ODS / ODP / ODG and flat ODF (repeated cells bounded), OOXML Word and PowerPoint from
their XML (macro-enabled and template variants), XPS, Apple iWork ('09 XML, missing-preview message), legacy formats
through LibreOffice (a .doc and an .xls made by LibreOffice in the test, skipped without it), hostile XML refused.
"""

from __future__ import annotations

import gzip
import importlib.util
import shutil
import zipfile
from pathlib import Path

import pytest

from engine.knowledge.loaders import documents as loaders
from engine.formats.common import programs as format_programs
from engine.knowledge.loaders import office as office_loaders
from engine.knowledge.loaders.documents import load_document, load_document_full
from engine.formats.common.safety import FormatUnavailable, UnsafeDocument

NS = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
      'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
      'xmlns:presentation="urn:oasis:names:tc:opendocument:xmlns:presentation:1.0" xmlns:dc="http://purl.org/dc/elements/1.1/"')
META = (f'<?xml version="1.0"?><office:document-meta {NS}><office:meta><dc:title>Budget</dc:title><dc:creator>MainProfile</dc:creator>'
        '<dc:date>2024-06-07T10:00:00</dc:date></office:meta></office:document-meta>')


def make_odf(path: Path, body: str, mimetype: str) -> Path:
    manifest = ('<?xml version="1.0"?><manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
                f'manifest:version="1.2"><manifest:file-entry manifest:full-path="/" manifest:media-type="{mimetype}"/>'
                '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
                '<manifest:file-entry manifest:full-path="meta.xml" manifest:media-type="text/xml"/></manifest:manifest>')
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", mimetype)
        archive.writestr("META-INF/manifest.xml", manifest)
        archive.writestr("content.xml", f'<?xml version="1.0"?><office:document-content {NS} office:version="1.2">'
                                        f'<office:body>{body}</office:body></office:document-content>')
        archive.writestr("meta.xml", META)
    return path


SHEET = ('<office:spreadsheet><table:table table:name="Costs"><table:table-row><table:table-cell><text:p>Item</text:p></table:table-cell>'
         '<table:table-cell><text:p>Euro</text:p></table:table-cell><table:table-cell table:number-columns-repeated="16380"/></table:table-row>'
         '<table:table-row table:number-rows-repeated="2"><table:table-cell><text:p>Seeds</text:p></table:table-cell>'
         '<table:table-cell office:value-type="float" office:value="12.5"><text:p>12,50</text:p></table:table-cell></table:table-row>'
         '<table:table-row table:number-rows-repeated="1048000"><table:table-cell table:number-columns-repeated="16384"/></table:table-row>'
         '</table:table><table:table table:name="Empty"/></office:spreadsheet>')


def test_ods_sheets_repeats_bounded_and_metadata(tmp_path):
    document = load_document_full(make_odf(tmp_path / "budget.ods", SHEET, "application/vnd.oasis.opendocument.spreadsheet"))
    assert document.extractor == "odf-xml" and document.title == "Budget" and document.author == "MainProfile" and document.date == "2024-06-07"
    assert [s.location for s in document.sections] == ["sheet 'Costs'"]
    assert document.sections[0].text.splitlines() == ["| Item | Euro |", "|---|---|", "| Seeds | 12,50 |", "| Seeds | 12,50 |"]


SLIDES = ('<office:presentation><draw:page draw:name="p1"><draw:frame><draw:text-box><text:h>Welcome</text:h>'
          '<text:list><text:list-item><text:p>first point</text:p></text:list-item></text:list></draw:text-box></draw:frame>'
          '<presentation:notes><draw:frame><draw:text-box><text:p>Say hello</text:p></draw:text-box></draw:frame></presentation:notes></draw:page>'
          '<draw:page draw:name="p2"><draw:frame><table:table><table:table-row><table:table-cell><text:p>A</text:p></table:table-cell>'
          '<table:table-cell><text:p>B</text:p></table:table-cell></table:table-row></table:table></draw:frame></draw:page>'
          '<draw:page draw:name="empty"/></office:presentation>')


def test_odp_slides_notes_tables_and_odg_pages(tmp_path):
    document = load_document_full(make_odf(tmp_path / "talk.odp", SLIDES, "application/vnd.oasis.opendocument.presentation"))
    assert [s.location for s in document.sections] == ["slide 1", "slide 2"]
    assert document.sections[0].text == "Welcome\n- first point\nSpeaker notes: Say hello"
    assert "| A | B |" in document.sections[1].text
    drawing = SLIDES.replace("office:presentation", "office:drawing")
    pages = load_document_full(make_odf(tmp_path / "plan.odg", drawing, "application/vnd.oasis.opendocument.graphics"))
    assert [s.location for s in pages.sections] == ["page 1", "page 2"]


def test_flat_odf_files(tmp_path):
    flat = tmp_path / "budget.fods"
    flat.write_text(f'<?xml version="1.0"?><office:document {NS}><office:meta><dc:title>Flat</dc:title></office:meta>'
                    f'<office:body>{SHEET}</office:body></office:document>')
    document = load_document_full(flat)
    assert document.title == "Flat" and "| Seeds | 12,50 |" in document.sections[0].text
    text = tmp_path / "note.fodt"
    text.write_text(f'<?xml version="1.0"?><office:document {NS}><office:body><office:text><text:h>Head</text:h>'
                    '<text:section><text:p>Inside a section.</text:p></text:section></office:text></office:body></office:document>')
    assert "Inside a section." in load_document_full(text).sections[0].text


def test_hostile_odf_xml_refused(tmp_path):
    path = tmp_path / "evil.ods"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("content.xml", '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]>'
                                        f'<office:document-content {NS}><office:body>&b;</office:body></office:document-content>')
    with pytest.raises(UnsafeDocument):
        load_document(path)


@pytest.mark.skipif(importlib.util.find_spec("docx") is None, reason="python-docx not installed (it writes the fixture)")
def test_ooxml_word_variants_read_from_the_xml(tmp_path):
    import docx

    document = docx.Document()
    document.core_properties.title = "Macro report"
    document.add_heading("Findings", 1)
    document.add_paragraph("Tabs\tand text.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text, table.cell(1, 0).text, table.cell(1, 1).text = "k", "v", "a", "1"
    document.add_heading("Next", 2)
    document.add_paragraph("Second part.")
    source = tmp_path / "report.docx"
    document.save(source)
    macro = tmp_path / "report.docm"
    shutil.copy(source, macro)
    assert loaders.extractor_for(macro).name == "ooxml-xml"
    loaded = load_document_full(macro)
    assert loaded.title == "Macro report" and [s.location for s in loaded.sections] == ["section 'Findings'", "section 'Next'"]
    assert "Tabs\tand text." in loaded.sections[0].text and "| a | 1 |" in loaded.sections[0].text
    # the same reader is the fallback of .docx when python-docx is missing
    assert office_loaders.load_ooxml_word_document(source).sections == loaded.sections


@pytest.mark.skipif(importlib.util.find_spec("pptx") is None, reason="python-pptx not installed (it writes the fixture)")
def test_ooxml_slides_variants_read_from_the_xml(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches

    deck = Presentation()
    for title in ("First slide", "Second slide"):
        slide = deck.slides.add_slide(deck.slide_layouts[5])
        slide.shapes.title.text = title
    deck.slides[0].notes_slide.notes_text_frame.text = "Remember the intro"
    shape = deck.slides[1].shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4), Inches(1))
    for (row, column), value in {(0, 0): "Q", (0, 1): "R", (1, 0): "1", (1, 1): "2"}.items():
        shape.table.cell(row, column).text = value
    source = tmp_path / "deck.pptx"
    deck.save(source)
    show = tmp_path / "deck.ppsx"
    shutil.copy(source, show)
    document = load_document_full(show)
    assert document.extractor == "ooxml-xml" and [s.location for s in document.sections] == ["slide 1", "slide 2"]
    assert "First slide" in document.sections[0].text and "Speaker notes: Remember the intro" in document.sections[0].text
    assert "| Q | R |" in document.sections[1].text


def make_xps(path: Path) -> Path:
    page = ('<FixedPage xmlns="http://schemas.microsoft.com/xps/2005/06" Width="816" Height="1056">'
            '<Glyphs OriginX="96" OriginY="200" UnicodeString="world of paper" FontRenderingEmSize="12"/>'
            '<Glyphs OriginX="20" OriginY="201" UnicodeString="{}Hello the" FontRenderingEmSize="12"/>'
            '<Glyphs OriginX="20" OriginY="400" UnicodeString="Second line of the first page." FontRenderingEmSize="12"/></FixedPage>')
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("FixedDocumentSequence.fdseq", '<FixedDocumentSequence xmlns="http://schemas.microsoft.com/xps/2005/06">'
                                                         '<DocumentReference Source="Documents/1/FixedDocument.fdoc"/></FixedDocumentSequence>')
        archive.writestr("Documents/1/FixedDocument.fdoc", '<FixedDocument xmlns="http://schemas.microsoft.com/xps/2005/06">'
                                                           '<PageContent Source="Pages/2.fpage"/><PageContent Source="Pages/1.fpage"/></FixedDocument>')
        archive.writestr("Documents/1/Pages/1.fpage", page.replace("first", "second"))
        archive.writestr("Documents/1/Pages/2.fpage", page)
    return path


def test_xps_pages_in_document_order_with_lines(tmp_path):
    document = load_document_full(make_xps(tmp_path / "print.xps"))
    assert document.extractor == "xps-xml" and [s.location for s in document.sections] == ["page 1", "page 2"]
    assert document.sections[0].text == "Hello the world of paper\nSecond line of the first page."
    assert "second page" in document.sections[1].text


def test_iwork_legacy_xml_and_missing_preview_message(tmp_path, monkeypatch):
    legacy = tmp_path / "letter.pages"
    xml = ('<?xml version="1.0"?><sl:document xmlns:sl="x" xmlns:sf="y"><sf:stylesheet><sf:p>style junk</sf:p></sf:stylesheet>'
           '<sf:text-body><sf:p>Dear Anna,</sf:p><sf:p>the roses &amp; tulips arrived.</sf:p></sf:text-body></sl:document>')
    with zipfile.ZipFile(legacy, "w") as archive:
        archive.writestr("index.xml.gz", gzip.compress(xml.encode()))
    document = load_document_full(legacy)
    assert document.extractor == "iwork-xml" and document.sections[0].text == "Dear Anna,\nthe roses & tulips arrived."
    modern = tmp_path / "sheet.numbers"
    with zipfile.ZipFile(modern, "w") as archive:
        archive.writestr("Index/Document.iwa", b"\x00snappy")
        archive.writestr("preview.jpg", b"\xff\xd8")
    monkeypatch.setattr(format_programs, "find_program", lambda key: None)
    with pytest.raises(FormatUnavailable, match="export it from Numbers"):
        load_document(modern)
    not_zip = tmp_path / "server.key"
    not_zip.write_text("-----BEGIN PRIVATE KEY-----")
    with pytest.raises(FormatUnavailable):
        load_document(not_zip)


def test_every_libreoffice_extension_has_a_target():
    assert set(loaders.LIBREOFFICE_EXTENSIONS) <= set(office_loaders.LIBREOFFICE_TARGETS)
    assert {office_loaders.LIBREOFFICE_TARGETS[s] for s in (".doc", ".xls", ".ppt", ".vsd")} == {"odt", "ods", "odp", "odg"}


def test_legacy_formats_need_libreoffice(tmp_path, monkeypatch):
    monkeypatch.setattr(format_programs, "find_program", lambda key: None)
    assert ".doc" not in loaders.supported_extensions() and loaders.unavailable_formats()[".doc"] == "LibreOffice"
    details = loaders.unavailable_details()[".doc"]
    assert details["kind"] == "program" and "LibreOffice" in details["message"]
    path = tmp_path / "old.doc"
    path.write_bytes(b"\xd0\xcf\x11\xe0")
    with pytest.raises(FormatUnavailable, match="LibreOffice"):
        load_document(path)
    # formats with a pure reader stay supported without any program
    assert {".odt", ".ods", ".odp", ".fb2", ".mobi", ".cbz", ".xps", ".srt", ".tex", ".epub"} <= loaders.supported_extensions()


libreoffice = pytest.mark.skipif(format_programs.find_program("libreoffice") is None, reason="LibreOffice not installed")


MEMO = ('<office:text><text:h text:outline-level="1">Agenda</text:h><text:p>Discuss the harbour budget.</text:p>'
        '<table:table table:name="T"><table:table-column table:number-columns-repeated="2"/><table:table-row>'
        '<table:table-cell><text:p>Item</text:p></table:table-cell><table:table-cell><text:p>Cost</text:p></table:table-cell>'
        '</table:table-row><table:table-row><table:table-cell><text:p>Pier</text:p></table:table-cell>'
        '<table:table-cell><text:p>900</text:p></table:table-cell></table:table-row></table:table></office:text>')


@libreoffice
def test_doc_made_by_libreoffice_is_read_back(tmp_path):
    odt = make_odf(tmp_path / "memo.odt", MEMO, "application/vnd.oasis.opendocument.text")
    doc_path = format_programs.libreoffice_convert(odt, "doc", tmp_path / "convert")     # a Word 97 file
    assert doc_path.suffix == ".doc" and doc_path.read_bytes()[:4] == b"\xd0\xcf\x11\xe0"
    document = load_document_full(doc_path)
    text = "\n".join(s.text for s in document.sections)
    assert document.extractor == "libreoffice" and document.title == "Budget"
    assert "Discuss the harbour budget." in text and "| Pier | 900 |" in text
    assert "section 'Agenda'" in [s.location for s in document.sections]


@libreoffice
@pytest.mark.skipif(importlib.util.find_spec("openpyxl") is None, reason="openpyxl not installed (it writes the fixture)")
def test_xls_made_by_libreoffice_is_read_back(tmp_path):
    from openpyxl import Workbook

    book = Workbook()
    book.active.title = "Fish"
    book.active.append(["Species", "Kg"])
    book.active.append(["Tuna", 40])
    xlsx = tmp_path / "catch.xlsx"
    book.save(xlsx)
    xls = format_programs.libreoffice_convert(xlsx, "xls", tmp_path / "convert")
    document = load_document_full(xls)
    assert document.extractor == "libreoffice" and [s.location for s in document.sections] == ["sheet 'Fish'"]
    assert "| Tuna | 40 |" in document.sections[0].text


@pytest.mark.parametrize("suffix", [".docx", ".pptx", ".xlsx", ".docm", ".odt"])
def test_zip_bombs_refused_before_any_parser(tmp_path, suffix):
    if suffix in (".pptx", ".xlsx", ".docx") and loaders.extractor_for(Path(f"a{suffix}")).name == "libreoffice":
        pytest.skip("read through LibreOffice here")
    path = tmp_path / f"bomb{suffix}"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", b" " * (24 * 1024 * 1024))
    with pytest.raises(UnsafeDocument, match="archive refused"):
        load_document(path)
