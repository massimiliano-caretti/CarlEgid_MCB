"""
fetch_webpage(question=...): the answer a page gives, not the whole page (T5, like Claude Code's WebFetch prompt).

The page is parsed and saved whole to the chat's pages folder as before (read_file can still read every line); the
page reader answers the question from the page text alone, in one side request with no chat history and no tools,
low temperature (engine/tools/web/page_reader.py, RG-4: a separate small model when one runs without evicting the
chat's model, so the chat's prompt cache stays as it is; else the chat's model, with the turn's options, and the
result says why). The tool result is the source header, who read it, that answer and the path of the full text: a
long documentation page costs a few hundred tokens instead of thousands. No answer (the call failed, an empty reply) =
the page result exactly as without the question. HTML pages, PDFs and plain text pages alike.
"""

from __future__ import annotations

import asyncio
import logging

from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.core.service_views import ChatWorkspace

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Limits of the chat's own model reading the page
# --------------------------------------------------------------------------- #

MAX_QUESTION_CHARS = 500
PAGE_SHARE = 0.6                  # of the context window, in characters (~3 per token), for the page text
MIN_PAGE_CHARS, MAX_PAGE_CHARS = 8_000, 120_000


def page_budget(window_tokens: int) -> int:
    return max(MIN_PAGE_CHARS, min(MAX_PAGE_CHARS, int(window_tokens * 3 * PAGE_SHARE)))


# --------------------------------------------------------------------------- #
# The tool path
# --------------------------------------------------------------------------- #

def _question(arguments: dict) -> str:
    return str(arguments.get("question") or "").strip()


def _saved(context: ToolContext, url: str, title: str, text: str, links=None) -> tuple[int, object]:
    """The page registered as a source of the chat and saved whole: (source number, path or None)."""
    from engine.tools.web.web import page_markdown, save_page_markdown

    services: ChatWorkspace = context.services
    number = services.sources.for_conversation(context.conversation_id).register(url, title, read=True)
    path = save_page_markdown(services, context.conversation_id, url, page_markdown(url, title, text, links))
    return number, path


async def answered_text(title: str, text: str, url: str, question: str, context: ToolContext,
                        links=None, header: str = "") -> ToolResult | None:
    """The page's answer to `question` as the tool result; None when there is none (the caller formats the page)."""
    from engine.security.guards.injection_guard import MODEL_WARNING, suspicious_phrases
    from engine.tools.web import page_reader

    if not text.strip():
        return None
    question = question[:MAX_QUESTION_CHARS]
    reader = await page_reader.choose(context.services, context.model_name, bool(getattr(context, "restricted", False)))
    answer, excerpt = await page_reader.read(context.services, reader, question, url, text)
    if not answer:
        return None
    number, path = await asyncio.to_thread(_saved, context, url, title.strip(), text, links)
    where = f"\n\n[Full page saved to {path}: read_file for the rest]" if path else ""
    # the answer may leave out what the page tried to make an assistant do: the chat's guard must still see it
    reasons = suspicious_phrases(excerpt)
    warning = MODEL_WARNING.format(reasons="; ".join(f"«{r}»" for r in reasons[:3])) if reasons else ""
    output = (f"SOURCE [{number}]\nTITLE: {title.strip()}\nURL: {url}\n{header}{page_reader.read_by(reader)}{warning}\n"
              f"ANSWER FROM THE PAGE to \"{question[:200]}\":\n{answer}{where}")
    services: ChatWorkspace = context.services
    return ToolResult(truncate(output, services.settings.agent.max_tool_output_chars))


async def answered_page(html: str, url: str, question: str, context: ToolContext, header: str = "") -> ToolResult | None:
    """An HTML page's answer to `question` (None: none)."""
    from engine.tools.web.web import ReadableTextParser

    def parse():
        parser = ReadableTextParser(url)
        parser.feed(html)
        return parser.title, parser.text(), parser.links

    title, text, links = await asyncio.to_thread(parse)
    return await answered_text(title, text, url, question, context, links, header)


async def page_result(format_page, html: str, url: str, arguments: dict, context: ToolContext,
                      header: str = "") -> ToolResult:
    """fetch_webpage's result for an HTML page: the answer to arguments["question"] when asked and found, else the page."""
    question = _question(arguments)
    if question and (answered := await answered_page(html, url, question, context, header)) is not None:
        return answered
    return await asyncio.to_thread(format_page, html, url, arguments, context)


async def text_result(format_text, title: str, text: str, url: str, arguments: dict, context: ToolContext,
                      header: str = "") -> ToolResult:
    """The same for a PDF's or a plain text page's text: format_text(title, text, url, context) without an answer."""
    question = _question(arguments)
    if question and (answered := await answered_text(title, text, url, question, context, None, header)) is not None:
        return answered
    return await asyncio.to_thread(format_text, title, text, url, context)
