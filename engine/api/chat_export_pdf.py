"""
The PDF of an exported chat, offline, through a program already installed (nothing is ever installed):

  page_pdf(services, html, markdown, title)   the HTML page (engine/formats/chat_export/html_page.py) printed by a
        headless Chrome / Chromium / Edge / Brave or wkhtmltopdf (the artifacts' engine/assistant/artifacts/kinds/
        pdf.py, the same printer as the document artifacts), else converted by LibreOffice (kinds/office.py), else
        typeset from the Markdown; with none of them a clear 503 that names what would make it and says the HTML
        export prints to PDF from any browser
  typeset_pdf(services, markdown, title)      the typeset PDF (pandoc + LuaLaTeX, no raw LaTeX from the content, no
        remote image): the chat's PDF before UNS-16, kept as the "pdf_latex" format

Both run the programs in a worker thread (the event loop never waits on them) and write only in a private temporary
folder: for a temporary chat the caller runs them inside its temporary_chat.turn, so that folder is in its own
TEMPORARY_CHAT/<id>/tmp and goes with the chat.
"""

from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path

from fastapi import HTTPException

from engine.core.i18n import mark, msg
from engine.core.service_views import SettingsView

PDF_TIMEOUT_S = 300
NO_PDF_TOOL = mark("PDF export needs Google Chrome, Chromium, wkhtmltopdf, LibreOffice or pandoc with LuaLaTeX, and none "
               "is installed (CarlEgid never installs them by itself). Export the chat as HTML and print it to PDF "
               "from the browser.")
NO_TYPESET = mark("The typeset PDF needs pandoc and LuaLaTeX, which are not installed: choose PDF or HTML instead.")

# Pandoc fetches every image of the Markdown while writing LaTeX: a web address written as an image (a map embed, a
# page) became a 500 ("Unknown graphics extension: .shtml") and every export reached the image hosts. Each image that
# is not a local PNG / JPEG / PDF file becomes a link to its address: no request leaves the computer.
LOCAL_IMAGES_ONLY = """
local raster = { png = true, jpg = true, jpeg = true, pdf = true }
function Image(image)
  local src = image.src
  local ext = (src:match("%.([%w]+)$") or ""):lower()
  local remote = src:match("^%a[%w+.-]*:") ~= nil
  local handle = (not remote and raster[ext]) and io.open(src, "rb") or nil
  if handle then handle:close() return nil end
  local label = #image.caption > 0 and image.caption or { pandoc.Str(src) }
  return pandoc.Link(label, src)
end
"""


def _pandoc(services: SettingsView) -> Path:
    return services.settings.agent.python_executable.parent / "pandoc"


def typeset_available(services: SettingsView) -> bool:
    return _pandoc(services).is_file() and shutil.which("lualatex") is not None


async def typeset_pdf(services: SettingsView, markdown: str, title: str) -> bytes:
    """Chat exported as a typeset PDF (pandoc + LuaLaTeX, without raw LaTeX from the content, no remote image)."""
    from engine.tools.code.execution import run_process
    from engine.tools.files.documents import SAFE_TEX_ENV

    with tempfile.TemporaryDirectory(prefix="carlegid-export-") as tmp:
        source, target = Path(tmp) / "chat.md", Path(tmp) / "chat.pdf"
        source.write_text(markdown.replace("📎", "Attachment:"), encoding="utf-8")
        images = Path(tmp) / "local_images.lua"
        images.write_text(LOCAL_IMAGES_ONLY, encoding="utf-8")
        code, output = await run_process(
            [str(_pandoc(services)), "-f", "markdown-raw_tex-raw_attribute", "--lua-filter", str(images), str(source),
             "-o", str(target), "--pdf-engine=lualatex",
             "-V", "mainfont=DejaVu Serif", "-V", "monofont=DejaVu Sans Mono", "-V", "geometry:margin=2cm"],
            Path(tmp), PDF_TIMEOUT_S, extra_env=SAFE_TEX_ENV,
        )
        if code != 0 or not target.exists():
            raise HTTPException(status_code=500, detail=msg("PDF export failed: {details}", details=output[-400:]))
        return target.read_bytes()


async def page_pdf(services: SettingsView, html: str, markdown: str, title: str) -> bytes:
    from engine.assistant.artifacts.kinds import office
    from engine.assistant.artifacts.kinds.pdf import html_to_pdf, pdf_printer

    failures: list[str] = []
    if await asyncio.to_thread(pdf_printer):
        result = await asyncio.to_thread(html_to_pdf, html, f"{title}.pdf")
        if result.ok:
            return result.content
        failures.append(result.message)
    if await asyncio.to_thread(office.missing_office) is None:
        result = await asyncio.to_thread(office.export, html.encode("utf-8"), ".html", ("pdf",), f"{title}.pdf")
        if result.ok:
            return result.content
        failures.append(result.message)
    if typeset_available(services):
        return await typeset_pdf(services, markdown, title)
    if failures:
        raise HTTPException(status_code=500, detail=msg("PDF export failed: {details}", details="; ".join(failures)[-400:]))
    raise HTTPException(status_code=503, detail=msg(NO_PDF_TOOL))
