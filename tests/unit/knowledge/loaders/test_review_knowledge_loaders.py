"""Review r10b (engine/knowledge loaders): XML entity check in every encoding, dates, mail charsets, OOXML / iWork / XPS."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from engine.knowledge.loaders import documents as document_loaders, office as office_loaders
from engine.knowledge.loaders.documents import _iso_date, load_eml_document
from engine.formats.common.safety import UnsafeDocument, safe_xml
from engine.knowledge.loaders.markup import load_mhtml_document

ENTITY_BOMB = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE r [<!ENTITY a "aaaa">]><r>&a;</r>'


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", "utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be"])
def test_entity_declarations_are_refused_in_every_encoding(encoding):
    # UTF-16 big endian without a byte order mark used to pass the check (decoded as little endian) and expat read it
    with pytest.raises(UnsafeDocument):
        safe_xml(ENTITY_BOMB.encode(encoding))


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", "utf-16-le", "utf-16-be"])
def test_plain_xml_is_still_read_in_every_encoding(encoding):
    assert safe_xml(f'<?xml version="1.0" encoding="{encoding.upper()[:6]}"?><r>è</r>'.encode(encoding)).text == "è"


def test_iso_dates_need_a_real_day():
    assert _iso_date("2024-01-31") == "2024-01-31"
    assert _iso_date("D:20240131120000") == "2024-01-31"
    assert _iso_date("2024-01-45") == "" and _iso_date("2024-01-00") == ""


def test_mail_bodies_keep_their_charset_when_the_parser_gives_up(tmp_path):
    raw = ("From: a@example.org\nSubject: test\nMIME-Version: 1.0\n"
           "Content-Type: text/plain; charset=iso-8859-1\nContent-Transfer-Encoding: quoted-printable\n\n"
           "Caff=E8 alle 10\n").encode("ascii")
    mail = tmp_path / "m.eml"
    mail.write_bytes(raw)
    assert "Caffè alle 10" in load_eml_document(mail).sections[0].text
    # A charset Python does not know: the bytes as UTF-8, never a crash
    unknown = tmp_path / "u.eml"
    unknown.write_bytes(raw.replace(b"iso-8859-1", b"x-no-such-charset").replace(b"=E8", b"=C3=A8"))
    assert "Caffè" in load_eml_document(unknown).sections[0].text
    page = tmp_path / "p.mht"
    page.write_bytes(b"MIME-Version: 1.0\nContent-Type: text/html; charset=x-unknown\n\n<html><body>Ciao</body></html>\n")
    assert load_mhtml_document(page).sections[0].text == "Ciao"


def test_iwork_xml_entities_are_decoded_once():
    data = ('<sl:document xmlns:sl="urn:sl" xmlns:sf="urn:sf"><sf:p>R&amp;D &amp;lt;draft&amp;gt; caf&#233;</sf:p>'
            '</sl:document>').encode()
    text = office_loaders._iwork_legacy_text(data)[0].text
    assert text == "R&D &lt;draft&gt; café"


W = office_loaders.W


def test_body_text_outline_level_is_not_a_heading(tmp_path):
    body = (f'<w:document xmlns:w="{W}"><w:body>'
            '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>Chapter</w:t></w:r></w:p>'
            '<w:p><w:pPr><w:outlineLvl w:val="9"/></w:pPr><w:r><w:t>Plain body text</w:t></w:r></w:p>'
            '</w:body></w:document>')
    path = tmp_path / "d.docm"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", body)
    document = office_loaders.load_ooxml_word_document(path)
    assert [s.location for s in document.sections] == ["section 'Chapter'"]
    assert "Plain body text" in document.sections[0].text


def test_malformed_xps_falls_back_to_mupdf(tmp_path, monkeypatch):
    path = tmp_path / "broken.xps"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Documents/1/Pages/1.fpage", "<FixedPage><Glyphs")       # not well-formed
    monkeypatch.setattr(office_loaders, "has_program", lambda key: key == "mupdf")
    monkeypatch.setattr(office_loaders, "mutool_pages", lambda source, work, limit: ["text of the page read by mutool"])
    document = office_loaders.load_xps_document(path)
    assert document.extractor == "mutool" and document.sections[0].text.startswith("text of the page")


def test_chm_pages_listed_once_in_toc_order(tmp_path, monkeypatch):
    from engine.knowledge.loaders import ebooks as ebook_loaders

    def fake_extract(path: Path, folder: Path):
        files = []
        for name, text in {"toc.hhc": '<object><param name="Name" value="B"><param name="Local" value="b.htm"></object>'
                                      '<object><param name="Name" value="B again"><param name="Local" value="b.htm"></object>',
                           "a.htm": "<p>page a text</p>", "b.htm": "<p>page b text</p>"}.items():
            target = folder / name
            target.write_text(text, encoding="utf-8")
            files.append(target)
        return type("Report", (), {"files": files})()

    import engine.tools.files.inspect as archive_tools
    monkeypatch.setattr(archive_tools, "safe_extract", fake_extract)
    document = ebook_loaders.load_chm_document(tmp_path / "help.chm")
    assert [s.location for s in document.sections] == ["page 1 · B", "page 2"]
    assert document_loaders.html_text("<p>x</p>") == "x"
