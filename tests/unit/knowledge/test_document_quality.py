"""
Document quality (To-do list 2, block 3, D1-D9):

  D1 extractor registry (available only with its package), extractor + quality + author per document;
  D2 ODT, EPUB, EML, RTF with the standard library (MSG only with extract_msg);
  D3 tables as Markdown tables in their position (Word, PowerPoint, CSV), speaker notes, the table header repeated
     in every chunk that continues a table;
  D4 per-file import report: indexed / partial / needs OCR / empty / skipped (secrets, size) / unsupported /
     corrupt / password-protected / failed, in the index, the sources list and the API;
  D5 identical files share their embeddings (content hash);
  D6 the chunks around an excerpt (search neighbours, appended by the tool while the output fits);
  D7 search filters: date range, types, name, author;
  D8 a follow-up question is searched with the previous request;
  D9 the reranker install guide (RAM / VRAM) as a "To do for you" proposal, the sub-questions shown.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import zipfile
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

import pytest

from engine.knowledge.loaders import documents as loaders
from engine.knowledge.loaders.documents import LoadedDocument, Section, load_document, load_document_full, rtf_text
from engine.knowledge.text_chunker import CHUNK_CHARS, TABLE_ROW, chunk_sections, table_header
from tests.unit.knowledge.test_document_rag import make_index, write


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# D1 / D2: registry and formats
# --------------------------------------------------------------------------- #

def test_extractor_registry_and_availability():
    assert loaders.extractor_for(Path("a.odt")).name == "odf-xml" and loaders.extractor_for(Path("A.EML")).name == "email"
    assert {".odt", ".epub", ".eml", ".rtf", ".docx", ".pdf"} <= loaders.SUPPORTED_EXTENSIONS
    assert loaders.extractor_for(Path("a.xyz")) is None and load_document(Path("a.xyz")) == []
    if importlib.util.find_spec("extract_msg") is None:
        assert loaders.unavailable_formats().get(".msg") == "extract_msg" and loaders.extractor_for(Path("a.msg")) is None
    else:
        assert loaders.extractor_for(Path("a.msg")).name == "extract_msg"
    unsupported = load_document_full(Path("a.xyz"))
    assert unsupported.sections == [] and unsupported.quality == loaders.QUALITY_EMPTY and unsupported.extractor == ""


ODT_CONTENT = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0">
<office:body><office:text>
<text:h text:outline-level="1">Garden plan</text:h>
<text:p>Plant the<text:s text:c="2"/>roses in March.</text:p>
<table:table><table:table-row><table:table-cell><text:p>Plant</text:p></table:table-cell><table:table-cell><text:p>Month</text:p></table:table-cell></table:table-row>
<table:table-row><table:table-cell><text:p>Roses</text:p></table:table-cell><table:table-cell><text:p>March</text:p></table:table-cell></table:table-row></table:table>
<text:list><text:list-item><text:p>water twice a week</text:p></text:list-item></text:list>
<text:h text:outline-level="1">Tools</text:h>
<text:p>A spade and a rake.</text:p>
</office:text></office:body></office:document-content>"""
ODT_META = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-meta xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0">
<office:meta><dc:title>Garden notes</dc:title><dc:creator>Anna</dc:creator><dc:date>2025-03-01T10:00:00</dc:date></office:meta>
</office:document-meta>"""


def test_odt_sections_tables_lists_and_metadata(tmp_path):
    path = tmp_path / "garden.odt"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        archive.writestr("content.xml", ODT_CONTENT)
        archive.writestr("meta.xml", ODT_META)
    document = load_document_full(path)
    assert document.title == "Garden notes" and document.author == "Anna" and document.date == "2025-03-01"
    assert document.extractor == "odf-xml" and document.quality == loaders.QUALITY_OK
    assert [section.location for section in document.sections] == ["section 'Garden plan'", "section 'Tools'"]
    first = document.sections[0].text
    assert "Plant the  roses in March." in first and "| Roses | March |" in first and "- water twice a week" in first
    assert first.index("Plant the") < first.index("| Plant | Month |") < first.index("- water")


def test_epub_chapters_from_the_spine(tmp_path):
    path = tmp_path / "sea.epub"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("META-INF/container.xml", '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
                         'version="1.0"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        archive.writestr("OEBPS/content.opf", '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
                         '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Sea stories</dc:title><dc:creator>Marco</dc:creator>'
                         '<dc:date>2024-05-02</dc:date></metadata><manifest><item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
                         '<item id="c2" href="text/ch2.xhtml" media-type="application/xhtml+xml"/></manifest>'
                         '<spine><itemref idref="c2"/><itemref idref="c1"/></spine></package>')
        archive.writestr("OEBPS/ch1.xhtml", "<html><head><title>The harbour</title></head><body><h1>The harbour</h1><p>Boats leave at dawn.</p></body></html>")
        archive.writestr("OEBPS/text/ch2.xhtml", "<html><body><h1>The storm</h1><p>Waves of six metres.</p><script>x()</script></body></html>")
    document = load_document_full(path)
    assert document.title == "Sea stories" and document.author == "Marco" and document.date == "2024-05-02"
    assert [s.location for s in document.sections] == ["chapter 1 · The storm", "chapter 2 · The harbour"]   # spine order
    assert "Waves of six metres." in document.sections[0].text and "x()" not in document.sections[0].text
    assert "Boats leave at dawn." in document.sections[1].text


def test_rtf_text_decodes_escapes_and_skips_metadata_groups(tmp_path):
    rtf = (r"{\rtf1\ansi\deff0{\fonttbl{\f0 Arial;}}{\*\generator Riched20}\pard Caff\'e8 at 9\par "
           r"Price: " "\\" "u8364? 12" r"\par\b bold\b0  end\par Row: a\cell b\cell\row}")
    assert rtf_text(rtf) == "Caffè at 9\nPrice: € 12\nbold end\nRow: a | b |"
    path = tmp_path / "note.rtf"
    path.write_text(rtf, encoding="utf-8")
    document = load_document_full(path)
    assert document.extractor == "rtf" and "Caffè at 9" in document.sections[0].text and document.sections[0].location == "lines 1-4"


def test_eml_headers_body_and_attachments(tmp_path):
    message = EmailMessage()
    message["From"] = "Anna <anna@example.org>"
    message["To"] = "me@example.org"
    message["Date"] = "Tue, 16 Sep 2025 09:30:00 +0200"
    message["Subject"] = "Garden invoice"
    message.set_content("<html><body><p>Total <b>120</b> euros.</p><p>Thanks</p></body></html>", subtype="html")
    message.add_attachment(b"%PDF-1.4 fake", maintype="application", subtype="pdf", filename="invoice.pdf")
    path = tmp_path / "invoice.eml"
    path.write_bytes(bytes(message))
    document = load_document_full(path)
    text = document.sections[0].text
    assert document.sections[0].location == "message" and document.extractor == "email"
    assert "Subject: Garden invoice" in text and "From: Anna <anna@example.org>" in text
    assert "Total 120 euros." in text and "Thanks" in text and "<b>" not in text
    assert text.endswith("Attachments: invoice.pdf")
    assert document.title == "Garden invoice" and document.date == "2025-09-16" and document.author.startswith("Anna")


# --------------------------------------------------------------------------- #
# D3: tables in position, speaker notes, header repeated in every chunk
# --------------------------------------------------------------------------- #

def test_docx_tables_stay_in_position_and_author_is_read(tmp_path):
    import docx

    document = docx.Document()
    document.core_properties.author = "Luca"
    document.add_heading("Costs", level=1)
    document.add_paragraph("Before the table.")
    table = document.add_table(rows=2, cols=2)
    for cell, text in zip(table.rows[0].cells, ("Item", "Price")):
        cell.text = text
    for cell, text in zip(table.rows[1].cells, ("Spade", "25")):
        cell.text = text
    document.add_paragraph("After the table.")
    document.add_heading("Notes", level=1)
    document.add_paragraph("Final note.")
    path = tmp_path / "costs.docx"
    document.save(str(path))
    loaded = load_document_full(path)
    assert loaded.author == "Luca" and loaded.extractor == "python-docx"
    assert [s.location for s in loaded.sections] == ["section 'Costs'", "section 'Notes'"]
    costs = loaded.sections[0].text
    assert costs.index("Before the table.") < costs.index("| Item | Price |") < costs.index("| Spade | 25 |") < costs.index("After the table.")
    assert "|---|---|" in costs


def test_pptx_tables_and_speaker_notes(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "Regions"
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(6), Inches(1)).table
    table.cell(0, 0).text, table.cell(0, 1).text = "Region", "Revenue"
    table.cell(1, 0).text, table.cell(1, 1).text = "Asia", "410"
    slide.notes_slide.notes_text_frame.text = "Mention the drop in Asia."
    path = tmp_path / "deck.pptx"
    deck.save(str(path))
    sections = load_document(path)
    assert len(sections) == 1 and sections[0].location == "slide 1"
    text = sections[0].text
    assert "Regions" in text and "| Asia | 410 |" in text and text.endswith("Speaker notes: Mention the drop in Asia.")


def test_csv_blocks_repeat_the_header_row(tmp_path):
    path = tmp_path / "people.csv"
    path.write_text("id,name\n" + "\n".join(f"{n},person {n}" for n in range(1, 101)) + "\n", encoding="utf-8")
    sections = load_document(path)
    assert [s.location for s in sections] == ["rows 2-81", "rows 82-101"]
    for section in sections:
        lines = section.text.splitlines()
        assert lines[0] == "| id | name |" and lines[1] == "|---|---|"
    assert "| 100 | person 100 |" in sections[1].text


def test_chunks_that_continue_a_table_start_with_its_header():
    rows = ["| code | description | amount |", "|---|---|---|"] + [f"| C-{n:04d} | item number {n} of the long order | {n * 3}.50 |"
                                                                  for n in range(1, 160)]
    section = Section("Order details\n\n" + "\n".join(rows), "page 1")
    chunks = chunk_sections([section])
    assert len(chunks) >= 3 and all(len(chunk.text) <= CHUNK_CHARS + 80 for chunk in chunks)
    for chunk in chunks[1:]:
        lines = chunk.text.splitlines()
        assert lines[0] == "| code | description | amount |" and lines[1] == "|---|---|---|"
        assert all(TABLE_ROW.match(line) for line in lines)                    # no half rows: cuts at row boundaries
    assert "| C-0159 |" in chunks[-1].text
    assert table_header("Intro\n| a | b |\n|---|---|\n| 1 | 2 |") == "| a | b |\n|---|---|\n"
    assert table_header("Intro\n| a | b |\n| 1 | 2 |") == "" and table_header("plain text") == ""


def test_text_quality_marks(tmp_path):
    from PIL import Image

    write(tmp_path, "note.txt", "A normal note with enough words to count as text.\n")
    assert load_document_full(tmp_path / "note.txt").quality == loaders.QUALITY_OK
    Image.new("RGB", (120, 60), "white").save(tmp_path / "scan.pdf", "PDF")
    scan = load_document_full(tmp_path / "scan.pdf")
    assert scan.quality == loaders.QUALITY_EMPTY and scan.pages_without_text == [1] and scan.extractor == "pypdf"
    sparse = LoadedDocument([Section("short", "page 1")], pages_without_text=[2, 3, 4])
    assert loaders.text_quality(sparse) == loaders.QUALITY_SPARSE


# --------------------------------------------------------------------------- #
# D4: per-file import report
# --------------------------------------------------------------------------- #

def test_import_report_covers_every_outcome(tmp_path, monkeypatch):
    from PIL import Image
    from pypdf import PdfWriter

    from engine.knowledge import index_build as module          # where the walk of a folder reads the limit

    monkeypatch.setattr(module, "MAX_FILE_BYTES", 2000)
    index, client, database = make_index(tmp_path)
    folder = tmp_path / "docs"
    write(folder, "notes.md", "# Notes\n\nThe boiler service is due in October.\n")
    write(folder, "credentials.json", '{"user": "me"}')
    write(folder, "big.txt", "x" * 3000)
    write(folder, "data.bin", "binary")
    write(folder, "blank.txt", "   \n\n")
    (folder / "corrupt.pdf").write_bytes(b"not a pdf at all")
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.encrypt("secret")
    with (folder / "locked.pdf").open("wb") as handle:
        writer.write(handle)
    Image.new("RGB", (120, 60), "white").save(folder / "scan.pdf", "PDF")
    source = index.add_source(str(folder), None)
    stats = run(index.index_source(source["id"]))
    assert stats["report"] == {"indexed": 1, "skipped_sensitive": 1, "too_large": 1, "unsupported": 1, "corrupt": 1,
                               "password_protected": 1, "needs_ocr": 1, "empty": 1}
    report = index.import_report(source["id"], None)
    assert report["path"] == str(folder.resolve()) and report["summary"] == stats["report"]
    by_name = {Path(row["path"]).name: row for row in report["files"]}
    assert by_name["notes.md"]["status"] == "indexed" and "chunks (markdown)" in by_name["notes.md"]["detail"]
    assert by_name["big.txt"]["status"] == "too_large" and "limit 0 MB" in by_name["big.txt"]["detail"]
    assert by_name["credentials.json"]["status"] == "skipped_sensitive"
    assert by_name["*.bin"]["status"] == "unsupported" and by_name["*.bin"]["detail"] == "1"
    assert by_name["locked.pdf"]["status"] == "password_protected" and by_name["corrupt.pdf"]["status"] == "corrupt"
    assert by_name["scan.pdf"]["status"] == "needs_ocr" and by_name["blank.txt"]["status"] == "empty"
    assert report["files"][-1]["status"] == "indexed"                        # problems first
    assert index.list_sources(None)[0]["report"]["indexed"] == 1
    assert index.import_report(source["id"], "someone-else") is None
    # The problem goes away with the file; a file that becomes readable is reported as indexed
    (folder / "big.txt").unlink()
    (folder / "data.bin").unlink()
    stats = run(index.index_source(source["id"]))
    assert "too_large" not in stats["report"] and "unsupported" not in stats["report"] and stats["report"]["indexed"] == 1
    assert index.remove_source(source["id"], None)
    assert not database.query("SELECT 1 FROM knowledge_import_reports WHERE source_id = ?", (source["id"],))


# --------------------------------------------------------------------------- #
# D5 / D6 / D7: shared embeddings, neighbours, filters
# --------------------------------------------------------------------------- #

def test_identical_files_share_their_embeddings(tmp_path):
    index, client, database = make_index(tmp_path)
    text = "# Report\n\nThe boiler service is due in October and costs 110 euros.\n"
    first = write(tmp_path / "a", "report.md", text)
    second = write(tmp_path / "b", "report.md", text)
    for path in (first, second):
        os.utime(path, (1_700_000_000, 1_700_000_000))
    run(index.index_source(index.add_source(str(tmp_path / "a"), None)["id"]))
    calls = len(client.embed_calls)
    source_b = index.add_source(str(tmp_path / "b"), None)
    run(index.index_source(source_b["id"]))
    assert len(client.embed_calls) == calls                                  # the twin's vectors were reused
    rows = database.query("SELECT f.content_hash, c.embedding FROM knowledge_chunks c JOIN knowledge_files f ON f.id = c.file_id")
    assert len(rows) == 2 and rows[0]["content_hash"] == rows[1]["content_hash"] and rows[0]["embedding"] == rows[1]["embedding"]
    second.write_text(text + "\nChanged.\n", encoding="utf-8")
    os.utime(second, (1_700_000_500, 1_700_000_500))
    run(index.index_source(source_b["id"]))
    assert len(client.embed_calls) == calls + 1                              # different content: embedded again


def test_search_returns_neighbouring_chunks_on_request(tmp_path):
    index, _, _ = make_index(tmp_path)
    paragraphs = ["The garden shed needs a new roof before winter. " * 20,
                  "The boiler service is due in October and costs 110 euros. " * 18,
                  "The car insurance renews in March with the same company. " * 20]
    write(tmp_path / "docs", "home.txt", "\n\n".join(paragraphs))
    run(index.index_source(index.add_source(str(tmp_path / "docs"), None)["id"]))
    plain = run(index.search("boiler service October", None, top_k=1))
    assert plain and plain[0].before == "" and plain[0].after == ""
    hit = run(index.search("boiler service October", None, top_k=1, neighbours=1))[0]
    assert "boiler service" in hit.text and "garden shed" in hit.before and "car insurance" in hit.after


def test_search_filters_by_date_type_name_and_author(tmp_path):
    import docx

    from engine.tools.personal.knowledge import search_filters

    index, _, _ = make_index(tmp_path)
    folder = tmp_path / "docs"
    old = write(folder, "old_boiler.md", "# Old\n\nThe boiler was serviced in 2023 by Rossi.\n")
    new = write(folder, "new_boiler.txt", "The boiler was serviced in 2025 by Rossi.\n")
    os.utime(old, (1_705_000_000, 1_705_000_000))              # 2024-01-11
    os.utime(new, (1_748_736_000, 1_748_736_000))              # 2025-06-01
    document = docx.Document()
    document.core_properties.author = "Luca Esposito"
    document.core_properties.created = document.core_properties.modified = datetime(2025, 6, 1)
    document.add_paragraph("The boiler contract was renewed by the office.")
    document.save(str(folder / "contract.docx"))
    run(index.index_source(index.add_source(str(folder), None)["id"]))

    def names(**filters):
        return sorted({Path(h.path).name for h in run(index.search("boiler", None, top_k=5, filters=filters or None))})

    assert names() == ["contract.docx", "new_boiler.txt", "old_boiler.md"]
    assert names(date_from="2025-01-01") == ["contract.docx", "new_boiler.txt"]
    assert names(date_to="2024-12-31") == ["old_boiler.md"]
    assert names(types=[".md"]) == ["old_boiler.md"] and names(name="new_") == ["new_boiler.txt"]
    assert names(author="luca") == ["contract.docx"] and names(author="nobody") == []
    hit = run(index.search("boiler", None, top_k=1, filters={"author": "luca"}))[0]
    assert hit.author == "Luca Esposito" and hit.date
    assert search_filters({"types": "PDF", "date_from": " 2024-01-01 ", "name": "", "author": None}) == {
        "types": [".pdf"], "date_from": "2024-01-01"}


# --------------------------------------------------------------------------- #
# D8 / D9: follow-up retrieval, the tool, the reranker proposal
# --------------------------------------------------------------------------- #

def test_follow_up_questions_search_with_the_previous_request(services, monkeypatch):
    from engine.agents.chat.runner import ChatRunner

    runner = ChatRunner(services)
    previous = "What is the status of invoice INV-2025-0212?"
    stored = [{"role": "user", "content": previous}, {"role": "assistant", "content": "Unpaid."}]
    monkeypatch.setattr(services.conversations, "list_messages", lambda conversation_id: list(stored))
    assert runner._document_query("also for the logo", {"id": "c1"}) == f"{previous}\nalso for the logo"
    assert runner._document_query("also for the logo", None) == "also for the logo"
    assert runner._document_query("Tell me about the launch date of the Orion portal", {"id": "c1"}).startswith("Tell me")
    stored.append({"role": "user", "content": "also for the logo"})          # this turn's message already stored
    assert runner._document_query("also for the logo", {"id": "c1"}) == f"{previous}\nalso for the logo"


def tool_context(services):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation(user_id=None)
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=None, user_id=None, restricted=False, computer_access=True)


def test_search_tool_shows_subquestions_neighbours_and_proposes_a_reranker(services, tmp_path, monkeypatch):
    from engine.knowledge.reranker import Reranker, RerankerStatus
    from engine.memory.user_actions import PROPOSED, user_action_store
    from engine.tools.personal.knowledge import SearchDocumentsTool

    async def unavailable(self):
        return RerankerStatus(reason="no model on disk")

    monkeypatch.setattr(Reranker, "status", unavailable)
    monkeypatch.setattr(services.settings.knowledge, "reranker", "auto")
    monkeypatch.setattr(services.settings.knowledge, "neighbour_chunks", 1)
    from tests.unit.knowledge.test_document_rag import FakeClient
    services.knowledge._client = FakeClient()
    paragraphs = ["The garden shed needs a new roof before winter. " * 20,
                  "The boiler service is due in October and costs 110 euros. " * 18,
                  "The car insurance renews in March with the same company. " * 20]
    write(tmp_path / "docs", "home.txt", "\n\n".join(paragraphs))
    write(tmp_path / "docs", "office.md", "# Office\n\nThe office boiler is serviced by Rossi Impianti in November.\n")
    run(services.knowledge.index_source(services.knowledge.add_source(str(tmp_path / "docs"), None)["id"]))
    context = tool_context(services)
    tool = SearchDocumentsTool()
    result = run(tool.run({"query": "boiler service", "queries": ["home boiler service month", "office boiler service month"],
                           "max_results": 3}, context))
    assert result.ok and result.output.startswith("Searched as: home boiler service month | office boiler service month")
    assert "context before]" in result.output or "context after]" in result.output
    filtered = run(tool.run({"query": "boiler service", "types": ["md"]}, context))
    assert "office.md" in filtered.output and "home.txt" not in filtered.output
    assert "No relevant excerpt found with these filters." in run(tool.run({"query": "boiler", "name": "nowhere"}, context)).output
    proposals = user_action_store(services).list(None, status=PROPOSED)
    assert len(proposals) == 1 and proposals[0]["title"] == "Install a reranker for better document answers"
    assert "huggingface-cli download ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF" in proposals[0]["command"]
    assert "reads the question and each excerpt" in proposals[0]["details"]
    run(tool.run({"query": "garden shed roof"}, context))
    assert len(user_action_store(services).list(None, status=PROPOSED)) == 1   # proposed once per user


def test_reranker_install_guide_explains_the_memory_needed():
    from engine.knowledge.reranker import RERANKER_MODEL_MB, RERANKER_MODEL_SUGGESTED, install_guide

    cpu = install_guide(ram_free_mb=16000, vram_free_mb=500)
    assert cpu["model"] == RERANKER_MODEL_SUGGESTED and cpu["memory_mb"] == RERANKER_MODEL_MB
    assert cpu["steps"][0].startswith("huggingface-cli download") and "it would stay on the CPU" in cpu["explanation"]
    assert "CPU (the default): 16000 MB of RAM free" in cpu["explanation"]
    assert "(fits)" in install_guide(None, 4000)["explanation"]
    assert "GPU" not in install_guide(None, None)["explanation"]


def test_report_and_status_api(isolated_settings, tmp_path):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    (tmp_path / "papers").mkdir()
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        source = services.knowledge.add_source(str(tmp_path / "papers"), None)
        services.knowledge._write_reports(source["id"], {str(tmp_path / "papers" / "x.pdf"): ("corrupt", "PdfReadError: EOF")}, set())
        report = client.get(f"/api/knowledge/sources/{source['id']}/report").json()
        assert report["summary"] == {"corrupt": 1} and report["files"][0]["status"] == "corrupt"
        assert client.get("/api/knowledge/sources/nope/report").status_code == 404
        assert client.get("/api/knowledge/sources").json()[0]["report"] == {"corrupt": 1}
        status = client.get("/api/knowledge/status").json()
        assert ".eml" in status["formats"] and "guide" in status["reranker"] and status["reranker"]["guide"]["steps"]
        assert isinstance(status["unavailable_formats"], dict)
