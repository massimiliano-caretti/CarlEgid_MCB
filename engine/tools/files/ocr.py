"""
OCR: text from images and scanned PDFs (photos of documents, receipts, printed pages).

Two modes:
  accurate  the vision model transcribes every page (excellent with accents, symbols, varied layouts)
  fast      RapidOCR (ONNX, local): suited to long documents
  auto      accurate up to ACCURATE_MAX_PAGES pages, fast beyond

The text is saved in outputs/<name>_ocr.txt. A page that gave no readable text (fewer than MIN_READABLE_CHARS
letters or digits: blank, too dark, blurred, a photo without text) is marked so in the file and named in the result,
never passed off as an empty page that was read.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.code.execution import run_process
from engine.core.service_views import MediaBackends, SettingsView

HELPERS_DIR = Path(__file__).resolve().parents[2] / "sandbox" / "helpers"
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
ACCURATE_MAX_PAGES = 4
MAX_PAGES = 200
PDF_RENDER_DPI = "200"
MIN_READABLE_CHARS = 3
UNREADABLE_MARK = "[no readable text on this page]"
LEGACY_MODES = {"accurata": "accurate", "veloce": "fast"}          # names of the modes before the conversion to English
TRANSCRIBE_PROMPT = ("Transcribe EXACTLY all the text of this page in its original language (do not translate it), "
                     "keeping the reading order, the line breaks and the tables (as rows separated by |). No comments.")


async def render_pdf_pages(pdf: Path, folder: Path) -> list[Path]:
    code, output = await run_process(
        ["pdftoppm", "-r", PDF_RENDER_DPI, "-png", "-l", str(MAX_PAGES), str(pdf), str(folder / "page")], folder, 600,
    )
    if code != 0:
        raise RuntimeError(f"conversion of the PDF failed: {output[-500:]}")
    return sorted(folder.glob("page*.png"))


def mark_unreadable(texts: list[str], page_count: int) -> tuple[list[str], list[int]]:
    """The page texts (one per page: a page the backend skipped counts as unreadable) with the unreadable ones
    marked, and their numbers (from 1)."""
    texts = [str(t or "") for t in texts] + [""] * max(page_count - len(texts), 0)
    unreadable = [i for i, t in enumerate(texts, 1) if sum(c.isalnum() for c in t) < MIN_READABLE_CHARS]
    return [UNREADABLE_MARK if i in unreadable else t for i, t in enumerate(texts, 1)], unreadable


class OcrDocumentTool(Tool):
    name = "ocr_document"
    path_scope = "file_read"
    paths_from_process_cwd = True
    group = "files"
    description = (
        "Extracts the TEXT of images, scanned PDFs or comics (max 200 pages) and saves it in outputs/. A PDF with "
        "text needs no OCR: summarize_document."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Absolute or ~/ path"},
            "mode": {"type": "string", "default": "auto", "description": "auto, accurate (vision model), fast; others: fast"},
        },
        "required": ["path"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        # at the first use: the readers of every document format are not needed to start (scripts/dev/profile_budget.py)
        from engine.knowledge.loaders.ebooks import COMIC_EXTENSIONS, comic_page_images

        source = Path(os.path.expanduser(str(arguments.get("path", "")))).resolve()
        if not source.is_file():
            return ToolResult.failure(f"file not found: {source}")
        suffix = source.suffix.lower()
        comic = suffix in COMIC_EXTENSIONS
        if suffix != ".pdf" and suffix not in IMAGE_EXTENSIONS and not comic:
            return ToolResult.failure("unsupported format: an image, a PDF or a comic (cbz, cbr, cb7, cbt) is needed")
        with tempfile.TemporaryDirectory(prefix="carlegid-ocr-") as tmp:
            if comic:
                # The page images of the comic, extracted with the safe extractor (limits, no links), at most MAX_PAGES
                try:
                    pages = (await asyncio.to_thread(comic_page_images, source, Path(tmp)))[:MAX_PAGES]
                except ValueError as exc:
                    return ToolResult.failure(f"comic not opened: {exc}")
            else:
                try:
                    pages = await render_pdf_pages(source, Path(tmp)) if suffix == ".pdf" else [source]
                except (RuntimeError, OSError) as exc:                  # OSError: pdftoppm (poppler) not installed
                    return ToolResult.failure(f"PDF pages not rendered: {exc}")
            if not pages:
                return ToolResult.failure("no pages to read")
            mode = arguments.get("mode") or "auto"
            mode = LEGACY_MODES.get(str(mode), mode)
            if mode == "auto":
                mode = "accurate" if len(pages) <= ACCURATE_MAX_PAGES else "fast"
            if mode == "accurate":
                await context.status(msg("Accurate OCR of {count} pages", count=len(pages)))
            else:
                await context.status(msg("Fast OCR of {count} pages", count=len(pages)))
            try:
                texts = await (self._accurate(pages, context) if mode == "accurate" else self._fast(pages, context))
            except (RuntimeError, OSError) as exc:
                return ToolResult.failure(str(exc))
        texts, unreadable = mark_unreadable(texts, len(pages))
        full_text = "\n\n".join(f"--- page {i} ---\n{t}" if len(texts) > 1 else t for i, t in enumerate(texts, 1))
        from engine.tools.media.subtitles import unique_output
        target = unique_output(context.workspace / "outputs", f"{source.stem}_ocr", ".txt")   # never replaces an earlier one
        target.write_text(full_text, encoding="utf-8")
        services: SettingsView = context.services
        warning = (f"Pages with no readable text (check the scan or try the other mode): "
                   f"{', '.join(map(str, unreadable))}.\n" if unreadable else "")
        return ToolResult(f"Text extracted ({mode}, {len(texts)} pages), saved in {target}:\n{warning}\n"
                          f"{truncate(full_text, services.settings.agent.max_tool_output_chars)}", files=[target])

    @staticmethod
    async def _accurate(pages: list[Path], context: ToolContext) -> list[str]:
        texts = []
        for number, page in enumerate(pages, 1):
            await context.status(msg("Accurate OCR: page {number}/{total}", number=number, total=len(pages)))
            services: MediaBackends = context.services
            texts.append(await services.vision.describe_path(page, TRANSCRIBE_PROMPT))
        return texts

    @staticmethod
    async def _fast(pages: list[Path], context: ToolContext) -> list[str]:
        services: SettingsView = context.services
        settings = services.settings.agent
        code, output = await run_process(
            [str(settings.python_executable), str(HELPERS_DIR / "rapid_ocr.py"), *map(str, pages)],
            context.workspace, settings.command_timeout_s,
        )
        if code != 0:
            raise RuntimeError(f"OCR failed: {output[-800:]}")
        texts = []
        for line in output.splitlines():
            try:
                texts.append(json.loads(line)["text"])
            except (json.JSONDecodeError, KeyError):
                continue
        return texts
