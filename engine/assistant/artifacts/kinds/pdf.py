"""
HTML to PDF for the kinds' .pdf exports, through a tool that is already installed: a headless Chrome / Chromium /
Edge / Brave (the web tools' own finder), else wkhtmltopdf. Nothing is ever installed; when neither is there the
export answers what is missing and that the page can still be printed to PDF from the browser.

  pdf_printer()            (name, path) of the tool that would run, or None
  missing_pdf_tool()       None, or the message an absent tool gives
  html_to_pdf(html, name)  ExportResult with the PDF bytes, or the reason it could not be made
The page is written to a private temporary folder; the browser gets its own throwaway profile and no network.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from engine.assistant.artifacts.kinds.base import ExportResult

PDF_TIMEOUT_S = 90
PDF_MEDIA_TYPE = "application/pdf"
NO_PDF_TOOL = ("PDF export needs Google Chrome, Chromium or wkhtmltopdf and none is installed. Install one of them "
               "(CarlEgid never installs it by itself), or open the page and use the browser's Print > Save as PDF.")


def _find_browser() -> str | None:
    from engine.tools.web.headless_browser import find_browser     # lazy: the web tools are a heavy import
    return find_browser()


def _find_wkhtmltopdf() -> str | None:
    from engine.core.platform.program_paths import which
    return which("wkhtmltopdf")


def pdf_printer() -> tuple[str, str] | None:
    browser = _find_browser()
    if browser:
        return "browser", browser
    wkhtml = _find_wkhtmltopdf()
    return ("wkhtmltopdf", wkhtml) if wkhtml else None


def missing_pdf_tool() -> str | None:
    return None if pdf_printer() else NO_PDF_TOOL


def _command(tool: str, program: str, page: Path, target: Path, profile: Path) -> list[str]:
    if tool == "wkhtmltopdf":
        return [program, "--quiet", "--enable-local-file-access", "--print-media-type", str(page), str(target)]
    return [program, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
            f"--user-data-dir={profile}", "--proxy-server=127.0.0.1:9", "--proxy-bypass-list=<-loopback>",
            "--no-pdf-header-footer", "--virtual-time-budget=4000", f"--print-to-pdf={target}", page.as_uri()]


def html_to_pdf(html: str, filename: str, runner=subprocess.run) -> ExportResult:
    """The page as a PDF; `runner` is subprocess.run (a test passes its own)."""
    found = pdf_printer()
    if not found:
        return ExportResult(False, message=NO_PDF_TOOL)
    tool, program = found
    with tempfile.TemporaryDirectory(prefix="carlegid-artifact-pdf-") as folder:
        root = Path(folder)
        page, target = root / "page.html", root / "page.pdf"
        page.write_text(html, encoding="utf-8")
        try:
            runner(_command(tool, program, page, target, root / "profile"), capture_output=True,
                   timeout=PDF_TIMEOUT_S, check=False)
        except (OSError, subprocess.SubprocessError) as error:
            return ExportResult(False, message=f"PDF export through {tool} failed: {error}")
        if not target.is_file() or target.stat().st_size == 0:
            return ExportResult(False, message=f"PDF export through {tool} produced no file")
        return ExportResult(True, filename, PDF_MEDIA_TYPE, target.read_bytes())
