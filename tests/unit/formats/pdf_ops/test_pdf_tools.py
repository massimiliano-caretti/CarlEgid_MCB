"""The pdf_ops / pdf_info tools (RG-2): the project's write path, undo, passwords kept out, OCR, selection, MCP."""

from __future__ import annotations

import asyncio
import shutil

import pytest
from pypdf import PdfReader

from engine.formats.pdf_ops.stamp import encrypt
from tests.support.samples.pdf_samples import fillable_form, outline_titles, scanned_page, text_pages, with_outline


def _context(services, folder):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=folder)


def _ops(arguments, context):
    from engine.tools.formats.pdf_ops import PdfOpsTool

    return asyncio.run(PdfOpsTool().run(arguments, context))


def _info(arguments, context):
    from engine.tools.formats.pdf_ops import PdfInfoTool

    return asyncio.run(PdfInfoTool().run(arguments, context))


def _text(path) -> str:
    return " ".join(page.extract_text() or "" for page in PdfReader(path).pages)


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "a.pdf").write_bytes(with_outline(3, "A"))
    (tmp_path / "b.pdf").write_bytes(with_outline(2, "B"))
    (tmp_path / "form.pdf").write_bytes(fillable_form())
    return tmp_path


def test_merge_writes_a_new_file_next_to_the_first_and_never_over_one(services, folder):
    context = _context(services, folder)
    result = _ops({"action": "merge", "paths": ["a.pdf", "b.pdf"], "bookmark_files": True}, context)
    assert result.ok and result.files == [folder / "a_merged.pdf"]
    assert "5 pages" in result.output and "Read back: 5 pages, 9 bookmarks" in result.output
    assert outline_titles(folder / "a_merged.pdf")[0] == ("a.pdf", 0, 0)
    again = _ops({"action": "merge", "paths": ["a.pdf", "b.pdf"]}, context)
    assert again.files == [folder / "a_merged_2.pdf"]


def test_split_into_a_folder_with_page_labels(services, folder):
    result = _ops({"action": "split", "path": "a.pdf", "ranges": ["1", "2-"], "output": "parts"},
                  _context(services, folder))
    assert result.ok and [path.name for path in result.files] == ["a_p1.pdf", "a_p2-3.pdf"]
    assert outline_titles(folder / "parts" / "a_p2-3.pdf") == [("A start", 0, 0), ("A p2", 1, 0), ("A p3", 1, 1)]


def test_replacing_a_file_asks_and_is_undone_by_the_restore_point(services, folder):
    from engine.tools.formats.pdf_ops import PdfOpsTool

    context = _context(services, folder)
    original = (folder / "b.pdf").read_bytes()
    arguments = {"action": "rotate", "path": "a.pdf", "degrees": 90, "output": "b.pdf"}
    tool = PdfOpsTool()
    assert tool.requires_confirmation(arguments, context)
    assert not tool.requires_confirmation({"action": "rotate", "path": "a.pdf", "degrees": 90}, context)
    store = services.checkpoints
    point = store.begin(context.conversation_id, "rotate turn")
    result = _ops(arguments, context)
    assert result.ok and [page.rotation for page in PdfReader(folder / "b.pdf").pages] == [90, 90, 90]
    store.restore(context.conversation_id, point)
    assert (folder / "b.pdf").read_bytes() == original


def test_writing_outside_the_working_folders_asks(services, folder, tmp_path_factory):
    from engine.tools.formats.pdf_ops import PdfOpsTool

    elsewhere = tmp_path_factory.mktemp("elsewhere")
    arguments = {"action": "rotate", "path": "a.pdf", "degrees": 90, "output": str(elsewhere / "r.pdf")}
    assert PdfOpsTool().requires_confirmation(arguments, _context(services, folder))


def test_protected_folders_are_refused(services, folder):
    from engine.core.settings import PROJECT_ROOT

    target = PROJECT_ROOT / "config" / "rg2_never.pdf"           # CarlEgid's own installation folder
    result = _ops({"action": "rotate", "path": "a.pdf", "degrees": 90, "output": str(target)},
                  _context(services, folder))
    assert not result.ok and "installation" in result.output and not target.exists()


def test_fill_form_flattened_and_read_back(services, folder):
    context = _context(services, folder)
    result = _ops({"action": "fill_form", "path": "form.pdf", "flatten": True,
                   "values": {"name": "Sample Applicant", "agree": True, "country": "France", "nmae": "x"}}, context)
    assert result.ok and result.files == [folder / "form_filled.pdf"]
    assert "Verified: no form field left; every text value is on its page" in result.output
    assert "Not applied: nmae: no such field (did you mean name?)" in result.output
    assert "Sample Applicant" in _text(folder / "form_filled.pdf") and PdfReader(folder / "form_filled.pdf").get_fields() is None


def test_pdf_info_lists_the_fields_and_the_scans(services, folder):
    (folder / "scan.pdf").write_bytes(scanned_page())
    context = _context(services, folder)
    form = _info({"path": "form.pdf"}, context)
    assert form.ok and "Form fields (5" in form.output
    assert "- country (choice, page 1, options: Italy | France): empty" in form.output
    assert "- code (text, page 1, read-only): 'X1'" in form.output
    scan = _info({"path": "scan.pdf"}, context)
    assert "Pages without a text layer (scans: pdf_ops ocr makes them searchable): 1" in scan.output
    assert "Bookmarks: 4" in _info({"path": "a.pdf"}, context).output


def test_passwords_never_reach_the_logs_and_the_encrypted_file_opens(services, folder):
    from engine.tools.formats.pdf_ops import PdfInfoTool, PdfOpsTool

    context = _context(services, folder)
    arguments = {"action": "encrypt", "path": "a.pdf", "password": "s3cret!", "allow": ["print"]}
    redacted = PdfOpsTool().redact_arguments(arguments, context)
    assert redacted["password"] == "••••" and "s3cret" not in PdfOpsTool().permission_summary(arguments)
    result = _ops(arguments, context)
    assert result.ok and "s3cret" not in result.output and "Readers may: print" in result.output
    locked = _info({"path": "a_encrypted.pdf"}, context)
    assert "ENCRYPTED" in locked.output and "decrypt" in locked.output
    assert "Bookmarks: 4" in _info({"path": "a_encrypted.pdf", "password": "s3cret!"}, context).output
    assert PdfInfoTool().redact_arguments({"path": "x", "password": "p"}, context)["password"] == "••••"
    refused = _ops({"action": "rotate", "path": "a_encrypted.pdf", "degrees": 90}, context)
    assert not refused.ok and "decrypt it first" in refused.output
    opened = _ops({"action": "decrypt", "path": "a_encrypted.pdf", "password": "s3cret!"}, context)
    assert opened.ok and "A page 1" in _text(folder / "a_encrypted_decrypted.pdf")


def test_watermark_text_and_refusals(services, folder):
    context = _context(services, folder)
    result = _ops({"action": "watermark", "path": "a.pdf", "text": "DRAFT", "pages": "1"}, context)
    assert result.ok and "DRAFT" in PdfReader(folder / "a_watermarked.pdf").pages[0].extract_text()
    both = _ops({"action": "watermark", "path": "a.pdf", "text": "x", "stamp": "b.pdf"}, context)
    assert not both.ok and "not both" in both.output


@pytest.mark.parametrize("arguments,message", [
    ({"action": "merge", "paths": ["a.pdf"]}, "two or more"),
    ({"action": "rotate", "path": "missing.pdf", "degrees": 90}, "file not found"),
    ({"action": "rotate", "path": "a.pdf"}, "degrees is required"),
    ({"action": "fill_form", "path": "form.pdf"}, "values is required"),
    ({"action": "encrypt", "path": "a.pdf"}, "password is required"),
    ({"action": "rotate", "path": "a.pdf", "degrees": 90, "output": "r.txt"}, "must be a .pdf"),
    ({"action": "explode", "path": "a.pdf"}, "action must be one of"),
])
def test_failures_say_what_to_do(services, folder, arguments, message):
    result = _ops(arguments, _context(services, folder))
    assert not result.ok and message in result.output


def test_a_file_that_is_not_a_pdf_is_refused(services, folder):
    (folder / "note.pdf").write_text("hello")
    result = _ops({"action": "rotate", "path": "note.pdf", "degrees": 90}, _context(services, folder))
    assert not result.ok and "not a PDF" in result.output


@pytest.mark.skipif(not (shutil.which("tesseract") and shutil.which("pdftoppm")),
                    reason="the searchable layer needs tesseract and pdftoppm (poppler-utils) on PATH")
def test_ocr_makes_a_scanned_page_searchable(services, folder):
    (folder / "scan.pdf").write_bytes(scanned_page())
    pages = text_pages([["This page already has text"]])
    (folder / "mixed.pdf").write_bytes(pages)
    context = _context(services, folder)
    assert "4711" not in _text(folder / "scan.pdf")
    result = _ops({"action": "ocr", "path": "scan.pdf"}, context)
    assert result.ok and result.files == [folder / "scan_searchable.pdf"], result.output
    text = _text(folder / "scan_searchable.pdf")
    assert "Invoice number 4711" in text and "Searchable scanned page" in text
    assert "machine-read" in result.output and "Read back, page 1: Invoice number 4711" in result.output
    # the picture is untouched: the page still draws its image
    assert PdfReader(folder / "scan_searchable.pdf").pages[0].images
    skipped = _ops({"action": "ocr", "path": "mixed.pdf"}, context)
    assert skipped.ok and "Nothing written" in skipped.output and "Already with text" in skipped.output
    missing = _ops({"action": "ocr", "path": "scan.pdf", "lang": "klingon"}, context)
    assert not missing.ok and "no language data for klingon" in missing.output


def test_ocr_without_tesseract_says_what_to_install(services, folder, monkeypatch):
    from engine.core.platform import program_paths

    (folder / "scan.pdf").write_bytes(scanned_page())
    monkeypatch.setattr(program_paths, "which", lambda name, *args, **kwargs: None)
    result = _ops({"action": "ocr", "path": "scan.pdf"}, _context(services, folder))
    assert not result.ok and "is not installed" in result.output and "poppler" in result.output


# --------------------------------------------------------------------------- #
# Declaration: catalogue, permissions, MCP, keyword selection
# --------------------------------------------------------------------------- #

def test_declaration():
    from engine.core.settings import get_settings
    from engine.integrations.mcp_server import DEFAULT_TOOLS
    from engine.tools.formats.pdf_ops import PdfInfoTool, PdfOpsTool
    from engine.tools.framework.catalogue import feature_of

    ops, info = PdfOpsTool(), PdfInfoTool()
    assert not ops.read_only and ops.keyword_only and not ops.definition().annotations.destructive_hint
    assert info.read_only and info.definition().annotations.read_only_hint
    permissions = get_settings().agent.permissions
    assert permissions["pdf_ops"] == permissions["pdf_info"] == "auto"
    assert "pdf_info" in DEFAULT_TOOLS and "pdf_ops" not in DEFAULT_TOOLS
    assert feature_of(ops) == feature_of(info) == "documents"


class _SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def _selected(text: str) -> list[str]:
    from engine.agents.tool_choice.tool_selector import ToolSelector
    from engine.tools.framework.registry import ToolRegistry

    selector = ToolSelector(ToolRegistry(), _SameVector(), "embed-model")
    return [tool.name for tool in asyncio.run(selector.select(text, computer_access=True, conversation_id="c1"))]


@pytest.mark.parametrize("text", ["merge these two PDFs", "unisci i pdf in un unico file", "split the pdf in two",
                                  "metti una filigrana sul pdf", "make this scanned pdf searchable",
                                  "compila il modulo pdf con i miei dati", "protect the pdf with a password",
                                  "fill in the form fields"])
def test_offered_by_keyword(text):
    assert {"pdf_ops", "pdf_info"} <= set(_selected(text))


@pytest.mark.parametrize("text", ["what's the weather tomorrow?", "riassumi questo pdf", "split the bill in two"])
def test_not_offered_to_unrelated_turns(text):
    assert "pdf_ops" not in _selected(text)


def test_a_pdf_open_with_the_wrong_bytes_in_memory_is_never_written(services, folder):
    """An input that fails to open writes nothing (the error comes before the write path)."""
    (folder / "locked.pdf").write_bytes(encrypt(text_pages([["x"]]), "pw"))
    before = sorted(path.name for path in folder.iterdir())
    result = _ops({"action": "watermark", "path": "locked.pdf", "text": "X"}, _context(services, folder))
    assert not result.ok and sorted(path.name for path in folder.iterdir()) == before


def test_a_signed_input_is_told_its_copy_carries_no_valid_signature(services, folder):
    from engine.formats.pdf_ops import is_signed
    from tests.support.samples.signature_samples import signed_pdf

    (folder / "signed.pdf").write_bytes(signed_pdf())
    assert is_signed((folder / "signed.pdf").read_bytes()) and not is_signed((folder / "a.pdf").read_bytes())
    result = _ops({"action": "rotate", "path": "signed.pdf", "degrees": 90}, _context(services, folder))
    assert result.ok and "carries no valid signature" in result.output
    plain = _ops({"action": "rotate", "path": "a.pdf", "degrees": 90}, _context(services, folder))
    assert "signature" not in plain.output
