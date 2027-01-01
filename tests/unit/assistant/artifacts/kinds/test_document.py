"""The document kind: Markdown to a styled page, and its md / html / pdf exports (the PDF tool detected, never
installed)."""

from __future__ import annotations

from pathlib import Path

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import pdf
from engine.assistant.artifacts.kinds.document import KIND
from tests.support.kind_pages import whole

SOURCE = {"index.md": "# Quarterly <report>\n\nSome *text*.\n\n<script>alert(1)</script>\n"}


def test_renders_a_themed_page_and_keeps_the_source(parse_html):
    files = kinds.render("document", SOURCE)
    assert files["index.md"] == SOURCE["index.md"].encode()
    parsed = parse_html(whole(files))                                  # its kind code inline
    html = whole(files)
    assert "<title>Quarterly &lt;report&gt;</title>" in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html and "alert(1)" not in "".join(parsed.scripts)
    code = [script for script in parsed.scripts if not script.startswith("{")]           # not the JSON islands
    assert len(code) == 1 and "CarlEgidDocEditor" in code[0]                             # only the editor
    # Save's converter and the sanitizer come on demand with the colour tools: a reader's page does not carry them
    assert "CarlEgidMarkdown =" not in code[0] and "CarlEgidDocMarkup =" not in code[0]
    bundle = next(data.decode() for path, data in files.items() if path.startswith("_vendor/carlegid-document-format."))
    assert bundle.index("CarlEgidDocMarkup =") < bundle.index("CarlEgidMarkdown =") < bundle.index("CarlEgidDocFormat")
    assert "prefers-color-scheme: dark" in html and 'name="viewport"' in html and "@media print" in html
    assert parsed.self_contained()


def test_validate_needs_the_markdown():
    assert KIND.validate({}) == ["a document needs index.md (its Markdown)"]
    assert KIND.validate(SOURCE) == []


def test_text_exports():
    md = kinds.export("document", "md", SOURCE, "Q3")
    assert md.ok and md.filename == "Q3.md" and md.content == SOURCE["index.md"].encode()
    html = kinds.export("document", "html", SOURCE)
    assert html.ok and html.content.startswith(b"<!doctype html>")
    assert html.ok and b"doc_editor" not in html.content and b"<script" not in html.content     # no editor
    assert not kinds.export("document", "pptx", SOURCE).ok


def _no_tools(monkeypatch):
    from engine.assistant.artifacts.kinds import office
    monkeypatch.setattr(pdf, "_find_browser", lambda: None)
    monkeypatch.setattr(pdf, "_find_wkhtmltopdf", lambda: None)
    monkeypatch.setattr(office, "missing_office", lambda: "LibreOffice is not installed")


def test_pdf_without_a_tool_says_what_is_missing(monkeypatch):
    _no_tools(monkeypatch)
    assert KIND.exports["pdf"].missing() == pdf.NO_PDF_TOOL
    result = kinds.export("document", "pdf", SOURCE)
    assert not result.ok and "Chrome" in result.message and "never installs" in result.message
    assert not pdf.html_to_pdf("<p>x</p>", "x.pdf").ok


def test_pdf_through_the_browser_found(monkeypatch):
    monkeypatch.setattr(pdf, "_find_browser", lambda: "/opt/chrome")
    seen = {}

    def runner(command, **options):
        seen["command"] = command
        target = next(part for part in command if part.startswith("--print-to-pdf=")).split("=", 1)[1]
        Path(target).write_bytes(b"%PDF-1.7 fake")

    result = pdf.html_to_pdf("<p>x</p>", "x.pdf", runner=runner)
    assert result.ok and result.content == b"%PDF-1.7 fake" and result.media_type == "application/pdf"
    assert seen["command"][0] == "/opt/chrome" and "--headless" in seen["command"]
    assert any(part.startswith("--proxy-server=") for part in seen["command"])          # no network


def test_pdf_falls_back_to_wkhtmltopdf(monkeypatch):
    monkeypatch.setattr(pdf, "_find_browser", lambda: None)
    monkeypatch.setattr(pdf, "_find_wkhtmltopdf", lambda: "/usr/bin/wkhtmltopdf")
    assert pdf.pdf_printer() == ("wkhtmltopdf", "/usr/bin/wkhtmltopdf")
    failed = pdf.html_to_pdf("<p>x</p>", "x.pdf", runner=lambda command, **options: None)
    assert not failed.ok and "produced no file" in failed.message
