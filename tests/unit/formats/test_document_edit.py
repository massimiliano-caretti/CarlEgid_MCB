"""
Pages / Word / OpenDocument documents opened, read and edited (owner 2026-11-11): read_file gives their text,
edit_document writes a NEW edited Word copy next to them (engine/formats/document_edit.py,
engine/tools/formats/document_edit.py, engine/tools/files/document_read.py). The original is never written.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import zipfile
from pathlib import Path

import pytest

docx = pytest.importorskip("docx")

from engine.formats import document_edit                                                    # noqa: E402
from engine.tools.files import document_read                                                # noqa: E402
from engine.tools.formats.document_edit import EditDocumentTool, edits_list                 # noqa: E402


def make_docx(path: Path, paragraphs: list[str]) -> Path:
    document = docx.Document()
    for text in paragraphs:
        document.add_paragraph(text)
    document.save(str(path))
    return path


def text_of(path: Path) -> list[str]:
    return [p.text for p in docx.Document(str(path)).paragraphs]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_plain_edit_gives_a_clean_new_copy_and_leaves_the_original(tmp_path):
    source = make_docx(tmp_path / "report.docx", ["Patients: 74 of 74.", "Summary"])
    before = digest(source)
    done = document_edit.edit_document(source, [{"find": "74", "replace": "75"},
                                                {"find": "Summary", "insert_after": " (revised)"},
                                                {"find": "missing words", "delete": True}])
    assert done.output == tmp_path / "report_edited.docx" and done.verified
    assert text_of(done.output) == ["Patients: 75 of 74.", "Summary (revised)"]           # the first match only
    assert digest(source) == before                                                        # never written
    assert len(done.applied) == 2 and "not found" in done.skipped[0]
    assert any("plain copy" in check and check.endswith("ok") for check in done.checks)
    xml = zipfile.ZipFile(done.output).read("word/document.xml").decode()
    assert "<w:ins" not in xml and "<w:del " not in xml                                    # no tracked change left
    again = document_edit.edit_document(source, [{"find": "Summary", "replace": "Abstract"}])
    assert again.output == tmp_path / "report_edited_2.docx"                               # an existing copy is kept


def test_tracked_edit_keeps_the_changes_marked(tmp_path):
    source = make_docx(tmp_path / "lease.docx", ["Rent is 500 euro."])
    done = document_edit.edit_document(source, [{"find": "500", "replace": "550", "occurrence": "all"}], tracked=True)
    xml = zipfile.ZipFile(done.output).read("word/document.xml").decode()
    assert done.verified and "<w:ins" in xml and "<w:del " in xml


def test_a_pages_document_is_converted_then_kept_as_word_off_a_mac(tmp_path, monkeypatch):
    pages = tmp_path / "article.pages"
    with zipfile.ZipFile(pages, "w") as archive:
        archive.writestr("Index/Document.iwa", b"\x00snappy")
    before = digest(pages)

    def convert(source, target, work):                                     # LibreOffice's conversion, stood in
        assert source == pages and target == "docx"
        (work / "out").mkdir(parents=True, exist_ok=True)
        return make_docx(work / "out" / "article.docx", ["Title: bipolar disorders", "74 users"])

    monkeypatch.setattr("engine.formats.common.programs.libreoffice_convert", convert)
    monkeypatch.setattr(document_edit.sys, "platform", "linux")
    done = document_edit.edit_document(pages, [{"find": "74", "replace": "75"}])
    assert done.output == tmp_path / "article_edited.docx" and done.pages_copy is None and done.verified
    assert text_of(done.output) == ["Title: bipolar disorders", "75 users"]
    assert digest(pages) == before
    assert any("converted by LibreOffice" in note for note in done.notes)
    assert any("kept as Word" in note and "only on a Mac" in note for note in done.notes)


def test_the_mac_save_script_quotes_the_paths(monkeypatch, tmp_path):
    assert document_edit.applescript_text(Path('/a "b"/c\\d')) == '"/a \\"b\\"/c\\\\d"'
    monkeypatch.setattr(document_edit.sys, "platform", "darwin")
    monkeypatch.setattr(document_edit, "PAGES_APP", tmp_path / "missing.app")
    assert "not installed" in document_edit.save_as_pages(tmp_path / "a.docx", tmp_path / "a.pages")


def test_only_word_processing_formats_are_editable():
    assert document_edit.editable(Path("a.PAGES")) and document_edit.editable(Path("b.odt"))
    assert not document_edit.editable(Path("c.pdf")) and not document_edit.editable(Path("d.numbers"))


def test_edits_argument_forms():
    assert edits_list('[{"find": "a", "replace": "b"}]') == [{"find": "a", "replace": "b"}]
    assert edits_list({"find": "a", "delete": True}) == [{"find": "a", "delete": True}]
    assert "non-empty" in edits_list([]) and "not valid JSON" in edits_list("[{")


def test_read_file_sees_the_text_of_a_document_only_when_it_is_one(tmp_path):
    legacy = tmp_path / "letter.pages"
    xml = '<sl:document xmlns:sl="x" xmlns:sf="y"><sf:text-body><sf:p>Dear Anna,</sf:p><sf:p>the roses.</sf:p>' \
          '</sf:text-body></sl:document>'
    with zipfile.ZipFile(legacy, "w") as archive:
        archive.writestr("index.xml.gz", gzip.compress(xml.encode()))
    assert document_read.is_document(legacy)
    result = asyncio.run(document_read.read_document(legacy, {}, 200, 2000, 65536))
    assert result.ok and "     1\tDear Anna,\n     2\tthe roses." in result.output
    assert "read-only view" in result.output and "[lines 1-2 of 2]" in result.output
    page = asyncio.run(document_read.read_document(legacy, {"start_line": 2, "max_lines": 1}, 200, 2000, 65536))
    assert "     2\tthe roses." in page.output and "Dear Anna" not in page.output
    assert not asyncio.run(document_read.read_document(legacy, {"start_line": 9}, 200, 2000, 65536)).ok
    key = tmp_path / "server.key"
    key.write_text("-----BEGIN PRIVATE KEY-----")
    text_docx = tmp_path / "notes.docx"
    text_docx.write_text("not a zip")
    assert not document_read.is_document(key) and not document_read.is_document(text_docx)


def test_the_tool_writes_the_copy_and_refuses_other_formats(tmp_path):
    from types import SimpleNamespace

    source = make_docx(tmp_path / "memo.docx", ["Meeting on Monday."])
    statuses = []

    async def status(text):
        statuses.append(text)

    settings = SimpleNamespace(agent=SimpleNamespace(max_tool_output_chars=8000))
    context = SimpleNamespace(code_root=tmp_path, services=SimpleNamespace(settings=settings), status=status)
    tool = EditDocumentTool()
    result = asyncio.run(tool.run({"path": "memo.docx", "edits": [{"find": "Monday", "replace": "Tuesday"}]}, context))
    assert result.ok and result.files == [tmp_path / "memo_edited.docx"] and "is unchanged" in result.output
    assert text_of(tmp_path / "memo_edited.docx") == ["Meeting on Tuesday."]
    (tmp_path / "data.pdf").write_bytes(b"%PDF-1.4")
    refused = asyncio.run(tool.run({"path": "data.pdf", "edits": [{"find": "a", "delete": True}]}, context))
    assert not refused.ok and ".pages" in refused.output
    nothing = asyncio.run(tool.run({"path": "memo.docx", "edits": [{"find": "Friday", "delete": True}]}, context))
    assert not nothing.ok and "nothing written" in nothing.output
