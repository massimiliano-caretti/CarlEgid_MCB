"""
read_file of images and PDF pages, seen by the turn's own model when it has vision (as Claude Code's Read tool).

An image read by a model that sees images comes back WITH its tool result: a copy downscaled to a token budget that
follows the context window is saved in the chat's folder and attached to the tool message (attachment kind
"model_image"); the context builder sends it as that message's image (engine/llm/context/context_builder/builder.py),
so it is part of the appended tool result and every later request of the turn extends the earlier one byte for byte.
A PDF read with `pages` gives those pages' text (pypdf) and, for a vision model, the images of the pages without a
text layer (scans) or of every page when asked; without a renderer (pdftoppm or PyMuPDF) it degrades to text with
a note. A model without vision keeps the text answers of before (analyze_image, ocr_document).
"""

from __future__ import annotations

import asyncio
import importlib.util
import io
import logging
import math
import re
import tempfile
from pathlib import Path

from engine.core.service_views import ConversationStorage, ModelAccess
from engine.tools.framework.base import ToolContext, ToolResult

logger = logging.getLogger(__name__)

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
VIEW_KIND = "model_image"               # attachment of a tool message: the picture its model was shown
VIEW_ORIGIN = "model_view"              # origin of that copy in the chat's file store
MAX_PDF_PAGES = 20                      # pages of one read_file(pages=...)
MIN_PAGE_TEXT_CHARS = 20                # less text on a page: no text layer (a scan), as the knowledge loader judges
PIXELS_PER_TOKEN = 28 * 28              # one patch of a Qwen-VL encoder: the costliest common one (others spend less)
MAX_IMAGE_SIDE = 1568                   # longest side shown (larger gains no detail on the local vision encoders)
MIN_IMAGE_TOKENS, MAX_IMAGE_TOKENS = 256, 1024
IMAGE_CONTEXT_SHARE = 20                # one image: at most 1/20 of the context window
PAGES_CONTEXT_SHARE = 4                 # the page images of one read: at most a quarter of the window
FALLBACK_CONTEXT = 16384                # the window when it is unknown
JPEG_QUALITY = 90
PAGES_PATTERN = re.compile(r"^\s*(\d+)\s*(?:-\s*(\d+))?\s*$")
IMAGES_WORDS = ("images", "image", "img")


# --------------------------------------------------------------------------- #
# Budgets: how many pixels and how many pictures the context window takes
# --------------------------------------------------------------------------- #

def image_token_budget(context_tokens: int) -> int:
    """Tokens one picture may cost: 1/20 of the window, between 256 and 1024."""
    window = context_tokens or FALLBACK_CONTEXT
    return max(MIN_IMAGE_TOKENS, min(MAX_IMAGE_TOKENS, window // IMAGE_CONTEXT_SHARE))


def page_image_limit(context_tokens: int) -> int:
    """Page images of one PDF read: a quarter of the window, each counted as the context estimate counts it."""
    from engine.llm.context.context_builder import TOKENS_PER_IMAGE

    window = context_tokens or FALLBACK_CONTEXT
    per_image = max(image_token_budget(window), TOKENS_PER_IMAGE)
    return max(1, min(MAX_PDF_PAGES, window // PAGES_CONTEXT_SHARE // per_image))


def fitted_size(width: int, height: int, budget_tokens: int) -> tuple[int, int]:
    """The size a picture is shown at: within the token budget and the longest side, never enlarged."""
    scale = min(1.0, math.sqrt(budget_tokens * PIXELS_PER_TOKEN / max(1, width * height)),
                MAX_IMAGE_SIDE / max(1, width, height))
    return max(1, int(width * scale)), max(1, int(height * scale))


# --------------------------------------------------------------------------- #
# The downscaled copy the model is shown
# --------------------------------------------------------------------------- #

def view_bytes(source: Path, budget_tokens: int) -> tuple[bytes, str, tuple[int, int], tuple[int, int]]:
    """
    (encoded picture, ".png" | ".jpg", shown size, original size): a JPEG stays a JPEG, everything else becomes a PNG
    (screenshots keep sharp text); transparency is flattened on white, an animated GIF gives its first frame.
    Raises OSError / ValueError for a file that is not a decodable image.
    """
    from PIL import Image

    with Image.open(source) as image:
        original = image.size
        shown = fitted_size(*original, budget_tokens)
        jpeg = image.format == "JPEG"
        if jpeg:
            image.draft("RGB", shown)               # decodes a large JPEG at a reduced scale (much faster)
        frame = image.convert("RGBA") if image.mode in ("P", "PA", "LA", "RGBA", "La") else image.convert("RGB")
        if frame.mode == "RGBA":
            flat = Image.new("RGB", frame.size, (255, 255, 255))
            flat.paste(frame, mask=frame.split()[3])
            frame = flat
        if frame.size != shown:
            frame = frame.resize(shown, Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        if jpeg:
            frame.save(buffer, "JPEG", quality=JPEG_QUALITY)
        else:
            frame.save(buffer, "PNG", optimize=False)
    return buffer.getvalue(), ".jpg" if jpeg else ".png", shown, original


def save_view(context: ToolContext, name: str, data: bytes) -> dict:
    """The copy saved in the chat's folder (served like any chat file) as a "model_image" attachment."""
    storage: ConversationStorage = context.services
    info = storage.files.save_bytes(context.conversation_id, name, data, origin=VIEW_ORIGIN)
    return {**info, "kind": VIEW_KIND}


async def sees_images(context: ToolContext) -> bool:
    """Whether the turn's model has vision (its capabilities; unknown: no)."""
    try:
        registry: ModelAccess = context.services
        info = await registry.models.get(context.model_name)
    except Exception as exc:                        # a registry error: the text answers of before
        logger.debug("Model capabilities not read: %s", exc)
        return False
    return bool(info is not None and info.has_vision)


def _kilobytes(size: int) -> str:
    return f"{size / 1024:.0f} KB" if size < 1024 ** 2 else f"{size / 1024 ** 2:.1f} MB"


# --------------------------------------------------------------------------- #
# read_file of an image
# --------------------------------------------------------------------------- #

async def read_image(path: Path, context: ToolContext, context_tokens: int) -> ToolResult:
    """The image as a picture of the tool result, with one line on what it is and how it is shown."""
    try:
        data, suffix, shown, original = await asyncio.to_thread(view_bytes, path, image_token_budget(context_tokens))
    except Exception as exc:                        # Pillow over any file: unreadable is an answer, not a crash
        return ToolResult.failure(f"image not decoded ({path.name}): {exc}; analyze_image or inspect_file may read it")
    view = save_view(context, f"{path.stem}.view{suffix}", data)
    scaled = f", shown at {shown[0]}x{shown[1]}" if shown != original else ""
    line = f"Image {path}: {original[0]}x{original[1]} px, {_kilobytes(path.stat().st_size)}{scaled} (attached)."
    return ToolResult(line, images=[view])


# --------------------------------------------------------------------------- #
# read_file of PDF pages
# --------------------------------------------------------------------------- #

def parse_pages(value) -> tuple[list[int], bool]:
    """
    ("3" | "1-5" | "2,4-6", optionally followed by "images") -> (page numbers in order, page images asked).
    Raises ValueError with the reason (bad format, a page 0, a reversed range, more than MAX_PDF_PAGES).
    """
    text = str(value if value is not None else "").strip().lower()
    images = False
    for word in IMAGES_WORDS:
        if text.endswith(word):
            images, text = True, text[:-len(word)].rstrip(" :;,+")
            break
    pages: list[int] = []
    for part in text.split(","):
        match = PAGES_PATTERN.match(part)
        if not match:
            raise ValueError(f'pages must be like "3", "1-5" or "2,4-6" (got {value!r})')
        first, last = int(match[1]), int(match[2] or match[1])
        if first < 1 or last < first:
            raise ValueError(f"pages {part.strip()!r}: pages start at 1 and a range goes upwards")
        if last - first >= MAX_PDF_PAGES:             # checked before the range is built ("1-1000000")
            raise ValueError(f"at most {MAX_PDF_PAGES} pages per read: read the next ones in another call")
        pages.extend(number for number in range(first, last + 1) if number not in pages)
        if len(pages) > MAX_PDF_PAGES:
            raise ValueError(f"at most {MAX_PDF_PAGES} pages per read: read the next ones in another call")
    return pages, images


def pdf_page_texts(path: Path, pages: list[int]) -> tuple[int, dict[int, str]]:
    """(page count, {page: text}) of the asked pages that exist; pypdf, as the PDF loaders of the engine."""
    from pypdf import PdfReader

    reader = PdfReader(str(path), strict=False)
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("the PDF is encrypted")
    count = len(reader.pages)
    return count, {number: reader.pages[number - 1].extract_text() or "" for number in pages if number <= count}


def pdf_renderer() -> str:
    """The page renderer found ("pdftoppm", "pymupdf"), "" when none is installed (never installed by CarlEgid)."""
    from engine.core.platform.program_paths import which

    if which("pdftoppm"):
        return "pdftoppm"
    return "pymupdf" if importlib.util.find_spec("fitz") is not None else ""


def _render_pymupdf(pdf: Path, page: int, folder: Path) -> Path | None:
    import fitz

    with fitz.open(str(pdf)) as document:
        target = folder / f"page{page}.png"
        document[page - 1].get_pixmap(dpi=150).save(str(target))
    return target


async def render_page(pdf: Path, page: int, folder: Path, renderer: str) -> Path | None:
    """One page as a PNG in `folder` (None when the renderer fails)."""
    if renderer == "pdftoppm":
        from engine.knowledge.ocr import render_pdf_page

        return await render_pdf_page(pdf, page, folder)
    try:
        return await asyncio.to_thread(_render_pymupdf, pdf, page, folder)
    except Exception as exc:                        # a damaged page: its text stays
        logger.info("Page %d of %s not rendered: %s", page, pdf, exc)
        return None


async def read_pdf_pages(path: Path, value, context: ToolContext, context_tokens: int, byte_cap: int) -> ToolResult:
    """The text of the asked pages; the page images a vision model gets (scans, or every page with "images")."""
    try:
        asked, want_images = parse_pages(value)
    except ValueError as exc:
        return ToolResult.failure(str(exc))
    try:
        count, texts = await asyncio.to_thread(pdf_page_texts, path, asked)
    except Exception as exc:                        # pypdf over a stranger's file: any error is "unreadable"
        return ToolResult.failure(f"PDF not read ({path.name}): {exc}")
    if not texts:
        return ToolResult.failure(f"the PDF has {count} pages: pages {value!r} are past the end")
    vision = await sees_images(context)
    imaged = [n for n, text in texts.items() if want_images or len(text.strip()) < MIN_PAGE_TEXT_CHARS] if vision else []
    renderer = pdf_renderer() if imaged else ""
    limit = page_image_limit(context_tokens)
    views, shown, notes = await _page_views(path, imaged[:limit], context, context_tokens, renderer)
    share = max(512, byte_cap // len(texts))
    parts = [f"PDF {path}: {count} pages; pages {', '.join(map(str, texts))} below."]
    for number, text in texts.items():
        body = text.strip()
        if len(body.encode("utf-8")) > share:
            body = body.encode("utf-8")[:share].decode("utf-8", "ignore") + "\n[page text cut at the read limit]"
        if len(body) < MIN_PAGE_TEXT_CHARS:
            body = (body + "\n" if body else "") + _no_text_note(number, vision, renderer, number in shown, notes)
        elif number in shown:
            body += "\n[the page image is attached]"
        parts.append(f"===== page {number} =====\n{body}")
    if imaged[limit:]:
        parts.append(f"[{len(imaged) - limit} more page images do not fit this context in one read "
                     f"(at most {limit}): pages {', '.join(map(str, imaged[limit:]))} in another call]")
    missing = [n for n in asked if n > count]
    if missing:
        parts.append(f"[pages {', '.join(map(str, missing))} are past the end: the PDF has {count} pages]")
    return ToolResult("\n".join(parts), images=views or None)


async def _page_views(path: Path, pages: list[int], context: ToolContext, context_tokens: int,
                      renderer: str) -> tuple[list[dict], set[int], dict[int, str]]:
    """The rendered pages as model pictures: (attachments, pages shown, {page: why it is not shown})."""
    if not pages or not renderer:
        return [], set(), {}
    budget = image_token_budget(context_tokens)
    views, shown, notes = [], set(), {}
    with tempfile.TemporaryDirectory(prefix="carlegid-read-pdf-") as folder:
        for number in pages:
            rendered = await render_page(path, number, Path(folder), renderer)
            if rendered is None:
                notes[number] = "the page could not be rendered"
                continue
            try:
                data, suffix, _, _ = await asyncio.to_thread(view_bytes, rendered, budget)
            except Exception as exc:
                notes[number] = f"the rendered page was not decoded ({exc})"
                continue
            views.append(save_view(context, f"{path.stem}.page{number}{suffix}", data))
            shown.add(number)
    return views, shown, notes


def _no_text_note(number: int, vision: bool, renderer: str, shown: bool, notes: dict[int, str]) -> str:
    """What a page without a text layer gives instead of its text."""
    if shown:
        return "[no text layer (a scanned page): its image is attached]"
    if not vision:
        return "[no text layer (a scanned page); this model does not see images: ocr_document reads it]"
    if not renderer:
        return ("[no text layer (a scanned page); its image needs pdftoppm (poppler-utils) or PyMuPDF, none is "
                "installed: ocr_document reads it]")
    return f"[no text layer (a scanned page); {notes.get(number, 'its image did not fit this read')}]"


# --------------------------------------------------------------------------- #
# Entry point of read_file
# --------------------------------------------------------------------------- #

async def read_visual(path: Path, arguments: dict, context: ToolContext, context_tokens: int,
                      byte_cap: int) -> ToolResult | None:
    """The answer of read_file for an image seen by the model or for PDF pages; None = read it as before."""
    suffix = path.suffix.lower()
    pages = arguments.get("pages")
    if pages not in (None, ""):
        if suffix != ".pdf":
            return ToolResult.failure("pages is for PDF files only")
        return await read_pdf_pages(path, pages, context, context_tokens, byte_cap)
    if suffix in IMAGE_SUFFIXES and await sees_images(context):
        return await read_image(path, context, context_tokens)
    return None


def binary_message(path: Path) -> str:
    """The refusal of a binary file (a PDF is told about `pages`)."""
    message = "binary file: use run_python to process it or analyze_image if it is an image"
    if path.suffix.lower() == ".pdf":
        message += f'; a PDF: read_file with pages="1-5" (at most {MAX_PDF_PAGES}) gives its pages'
    return message
