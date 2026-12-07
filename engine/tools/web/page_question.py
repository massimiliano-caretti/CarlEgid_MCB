"""
fetch_webpage(question=...): the answer a page gives, not the whole page (T5, like Claude Code's WebFetch prompt).

The page is parsed and saved whole to the chat's pages folder as before (read_file can still read every line); the
model already loaded answers the question from the page text alone, in one side request with no chat history and no
tools, low temperature, the turn's context options (so the loaded model is reused, never swapped). The tool result is
the source header, that answer and the path of the full text: a long documentation page costs a few hundred tokens
instead of thousands. No answer (the call failed, an empty reply) = the page result exactly as without the question.
"""

from __future__ import annotations

import asyncio
import logging
import re

from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.core.service_views import ChatWorkspace, ModelAccess

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Limits and the request to the model
# --------------------------------------------------------------------------- #

MAX_QUESTION_CHARS = 500
MAX_ANSWER_TOKENS = 700
PAGE_SHARE = 0.6                  # of the context window, in characters (~3 per token), for the page text
MIN_PAGE_CHARS, MAX_PAGE_CHARS = 8_000, 120_000
PROMPT = """Answer the question using ONLY the web page below. Quote the exact lines that matter (code, numbers,
names) and keep them verbatim. If the page does not answer it, say so in one sentence and name what the page covers
instead. Be concise.

Question: {question}

Page ({url}):
{page}"""


def page_budget(window_tokens: int) -> int:
    return max(MIN_PAGE_CHARS, min(MAX_PAGE_CHARS, int(window_tokens * 3 * PAGE_SHARE)))


# --------------------------------------------------------------------------- #
# The tool path
# --------------------------------------------------------------------------- #

async def answered_page(html: str, url: str, question: str, context: ToolContext) -> ToolResult | None:
    """The page's answer to `question` as the tool result; None when there is none (the caller formats the page)."""
    from engine.tools.web.web import ReadableTextParser, page_markdown, save_page_markdown

    services: ChatWorkspace = context.services

    def parse():
        parser = ReadableTextParser(url)
        parser.feed(html)
        number = services.sources.for_conversation(context.conversation_id).register(url, parser.title, read=True)
        text = parser.text()
        path = save_page_markdown(services, context.conversation_id, url, page_markdown(url, parser.title, text,
                                                                                        parser.links))
        return parser.title.strip(), text, number, path

    title, text, number, path = await asyncio.to_thread(parse)
    if not text.strip():
        return None
    answer = await _ask(context, question[:MAX_QUESTION_CHARS], url, text)
    if not answer:
        return None
    where = f"\n\n[Full page saved to {path}: read_file for the rest]" if path else ""
    output = f"SOURCE [{number}]\nTITLE: {title}\nURL: {url}\n\nANSWER FROM THE PAGE to \"{question[:200]}\":\n{answer}{where}"
    return ToolResult(truncate(output, services.settings.agent.max_tool_output_chars))


async def _ask(context: ToolContext, question: str, url: str, text: str) -> str:
    services: ModelAccess = context.services
    options: dict = {}
    window = 8192
    try:
        model = await services.models.get(context.model_name)
        if model is not None:
            window = services.context_builder.context_window(model)
            options = dict(await services.memory_planner.options_for(model, window))
    except Exception as exc:                                 # the defaults of the model then
        logger.debug("Planned options not available for the page question: %s", exc)
    options.update({"temperature": 0.1, "num_predict": MAX_ANSWER_TOKENS})
    prompt = PROMPT.format(question=question, url=url, page=text[:page_budget(window)])
    try:
        reply = await services.ollama.chat(context.model_name, [{"role": "user", "content": prompt}], think=False,
                                           options=options)
    except Exception as exc:                                 # a help: the plain page result is returned instead
        logger.warning("Page question not answered (%s): %s", url, exc)
        return ""
    content = reply.get("content") if isinstance(reply, dict) else str(reply or "")
    return re.sub(r"<think>.*?</think>", "", content or "", flags=re.DOTALL).strip()


async def page_result(format_page, html: str, url: str, arguments: dict, context: ToolContext) -> ToolResult:
    """fetch_webpage's result for an HTML page: the answer to arguments["question"] when asked and found, else the page."""
    question = str(arguments.get("question") or "").strip()
    if question and (answered := await answered_page(html, url, question, context)) is not None:
        return answered
    return await asyncio.to_thread(format_page, html, url, arguments, context)
