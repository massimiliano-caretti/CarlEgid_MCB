"""
ocr_document (engine/tools/files/ocr.py): an earlier OCR text in outputs/ is never replaced, and a missing
converter / OCR failure is a tool error, not a crash.
"""

import asyncio
from types import SimpleNamespace

from engine.tools.files import ocr as ocr_tools
from engine.tools.files.ocr import OcrDocumentTool


def _context(tmp_path, vision=None):
    async def status(_text):
        return None

    settings = SimpleNamespace(agent=SimpleNamespace(max_tool_output_chars=10_000, python_executable="python",
                                                     command_timeout_s=10))
    services = SimpleNamespace(settings=settings, vision=vision)
    return SimpleNamespace(services=services, workspace=tmp_path / "workspace", status=status)


class _Vision:
    def __init__(self):
        self.count = 0

    async def describe_path(self, path, prompt):
        self.count += 1
        return f"text {self.count}"


def test_a_second_ocr_of_the_same_image_never_replaces_the_first(tmp_path):
    image = tmp_path / "receipt.png"
    image.write_bytes(b"\x89PNG")
    context = _context(tmp_path, _Vision())
    first = asyncio.run(OcrDocumentTool().run({"path": str(image), "mode": "accurate"}, context))
    second = asyncio.run(OcrDocumentTool().run({"path": str(image), "mode": "accurate"}, context))
    assert first.ok and second.ok
    outputs = context.workspace / "outputs"
    assert sorted(p.name for p in outputs.iterdir()) == ["receipt_ocr.txt", "receipt_ocr_2.txt"]
    assert (outputs / "receipt_ocr.txt").read_text() == "text 1"


def test_a_missing_pdf_converter_is_a_tool_error(tmp_path, monkeypatch):
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    async def missing(*args, **kwargs):
        raise FileNotFoundError("pdftoppm")

    monkeypatch.setattr(ocr_tools, "run_process", missing)
    result = asyncio.run(OcrDocumentTool().run({"path": str(pdf)}, _context(tmp_path)))
    assert not result.ok and "not rendered" in result.output


def test_unreadable_pages_are_marked_and_named(tmp_path, monkeypatch):
    """F089: a page that gave no readable text is marked in the file and named in the result, never a silent blank."""
    pages = []
    for name in ("p1.png", "p2.png", "p3.png"):
        pages.append(tmp_path / name)
        pages[-1].write_bytes(b"\x89PNG")

    async def rendered(pdf, folder):
        return pages

    class Vision:
        answers = iter(["Invoice 2026/114 total 120,00 EUR", "  \n ", "~ -"])

        async def describe_path(self, path, prompt):
            return next(self.answers)

    monkeypatch.setattr(ocr_tools, "render_pdf_pages", rendered)
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    context = _context(tmp_path, Vision())
    result = asyncio.run(OcrDocumentTool().run({"path": str(pdf), "mode": "accurate"}, context))
    assert result.ok and "no readable text" in result.output and ": 2, 3." in result.output
    saved = (context.workspace / "outputs" / "scan_ocr.txt").read_text()
    assert "Invoice 2026/114" in saved and saved.count(ocr_tools.UNREADABLE_MARK) == 2


def test_a_page_the_backend_skipped_counts_as_unreadable():
    texts, unreadable = ocr_tools.mark_unreadable(["Page one text"], 2)
    assert unreadable == [2] and texts == ["Page one text", ocr_tools.UNREADABLE_MARK]
    assert ocr_tools.mark_unreadable(["ok text"], 1) == (["ok text"], [])
