"""
What a page says about the request, for a reader that cannot take the whole page (engine/agents/loop/live_pages.py,
which opens two or three pages by itself for a live fact: 8 KB of each would fill a small context), and PDF pages for
fetch_webpage (a timetable is often a PDF: live 2026-10-28, a Trenitalia PDF was result [1] and could not be opened).

  focus(terms)    while it is active, the saved-page output of the web tools shows only the lines with a value (a time,
                  a price, a duration) or one of the terms, EXCERPT_CHARS at most; no such line = the usual preview.
                  A context variable, not a tool argument: the model's schema stays as it is.
  pdf_page(...)   the text of a PDF through the usual page output (pypdf, when installed; else the plain refusal).
"""

from __future__ import annotations

import contextlib
import logging
import re
from contextvars import ContextVar
from io import BytesIO
from typing import Iterator
from urllib.parse import urlparse
from engine.core.service_views import ChatWorkspace

logger = logging.getLogger(__name__)

EXCERPT_CHARS = 3000
MAX_PDF_BYTES = 16 * 1024 ** 2
MAX_PDF_PAGES = 40
LINK_SECTION = "\n## Links\n"
HEADER_LINES = ("Source: ", "Retrieved: ", "# ")
_focus: ContextVar[tuple[str, ...]] = ContextVar("page_focus", default=())
# Multilingual page data: prices, times of day, durations
PRICE = re.compile(r"[£€$]\s?\d{1,6}(?:[.,]\d{1,2})?|\b\d{1,6}(?:[.,]\d{1,2})?\s?(?:€|EUR\b|GBP\b|euro\b|sterline\b)", re.I)
TIME = re.compile(r"(?<![\d:.,/])(?:[01]?\d|2[0-3])[:.][0-5]\d(?![\d:]|\.\d)")
DURATION = re.compile(r"\b\d{1,3}\s?(?:min\b|mins\b|minut\w+|h\b|hrs?\b|hours?\b|ore\b)|\b\d{1,2}h\s?\d{1,2}m?\b", re.I)


@contextlib.contextmanager
def focus(terms: tuple[str, ...] | list[str]) -> Iterator[None]:
    """The saved-page outputs inside this block show the lines about `terms` and the values."""
    token = _focus.set(tuple(term.lower() for term in terms if term))
    try:
        yield
    finally:
        _focus.reset(token)


def excerpt(markdown: str, terms: tuple[str, ...] | None = None, limit: int = EXCERPT_CHARS) -> str:
    """The lines of a saved page that hold a value or a term, in page order ("" = no focus, or no such line)."""
    terms = _focus.get() if terms is None else terms
    if not terms:
        return ""
    lines = [line for line in markdown.split(LINK_SECTION)[0].splitlines() if not line.startswith(HEADER_LINES)]
    kept: list[str] = []
    size = 0
    for index, line in enumerate(lines):
        low = line.lower()
        valued = bool(PRICE.search(line) or TIME.search(line) or DURATION.search(line))
        if not valued and not any(term in low for term in terms):
            continue
        before = lines[index - 1] if index and valued and lines[index - 1].startswith("## ") else ""
        for piece in (before, line[:400]):            # a value keeps its heading ("What time does the first train...")
            if piece and piece not in kept[-2:] and size + len(piece) < limit:
                kept.append(piece)
                size += len(piece) + 1
    return "\n".join(kept)


def is_pdf(content_type: str, url: str) -> bool:
    return "pdf" in content_type.lower() or urlparse(url).path.lower().endswith(".pdf")


def pdf_text(data: bytes) -> tuple[str, str]:
    """(title, text) of a PDF, MAX_PDF_PAGES pages at most ("" text: pypdf missing, encrypted, broken or scanned)."""
    try:
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            return "", ""
        title = str((reader.metadata or {}).get("/Title") or "").strip()
        return title, "\n".join(page.extract_text() or "" for page in reader.pages[:MAX_PDF_PAGES]).strip()
    except Exception as exc:                          # pure Python over a stranger's file: any error is "unreadable"
        logger.info("PDF not read: %s", exc)
        return "", ""


def text_page(title: str, text: str, url: str, context):
    """Text read from a document as a saved page of the chat (the output of fetch_webpage)."""
    from engine.tools.framework.base import ToolResult, truncate
    from engine.tools.web.web import page_markdown, saved_page_output

    services: ChatWorkspace = context.services
    number = services.sources.for_conversation(context.conversation_id).register(url, title, read=True)
    output = saved_page_output(services, context.conversation_id, url, page_markdown(url, title, text),
                               f"SOURCE [{number}]\nTITLE: {title}\nURL: {url}\n\n")
    return ToolResult(truncate(output, services.settings.agent.max_tool_output_chars))


__all__ = ["DURATION", "MAX_PDF_BYTES", "PRICE", "TIME", "excerpt", "focus", "is_pdf", "pdf_text", "text_page"]
