"""
Edits requested on a canvas document from the interface.

  transform_selection  rewrites only the selected passage following an instruction
                       ("shorter", "more formal", "translate to English"...), using the
                       text around it as context; without a selection the whole document
  export_document      turns the Markdown of the document into a file (docx, pdf, odt,
                       html, md) with the same pipeline as the create_document tool
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.i18n import msg
from engine.core.service_views import ModelAccess

if TYPE_CHECKING:
    from engine.app.container import EngineServices

CONTEXT_BEFORE_CHARS = 1500
CONTEXT_AFTER_CHARS = 800
MAX_PASSAGE_CHARS = 12000
EXPORT_FORMATS = ("md", "docx", "pdf", "odt", "html")

TRANSFORM_PROMPT = """You are editing a document together with its author. Rewrite ONLY the passage between the markers,
following the instruction. Keep the language and the Markdown formatting of the document unless the instruction says
otherwise. Reply with the new passage only: no comments, no quotes, no markers.

DOCUMENT TITLE: {title}

TEXT BEFORE THE PASSAGE (context, do not repeat it):
{before}

<<<PASSAGE>>>
{passage}
<<<END PASSAGE>>>

TEXT AFTER THE PASSAGE (context, do not repeat it):
{after}

INSTRUCTION: {instruction}"""


class CanvasEditError(ValueError):
    """The requested edit cannot be applied."""


async def transform_selection(services: ModelAccess, document: dict[str, Any], start: int, end: int, instruction: str) -> str:
    """Returns the full new content of the document after rewriting [start, end) (the whole text when empty)."""
    content = document["content"]
    start, end = max(0, min(start, len(content))), max(0, min(end, len(content)))
    if start >= end:
        start, end = 0, len(content)
    passage = content[start:end]
    if not passage.strip():
        raise CanvasEditError(msg("The document is empty"))
    if len(passage) > MAX_PASSAGE_CHARS:
        raise CanvasEditError(msg("The selected text is too long: select a smaller part"))
    prompt = TRANSFORM_PROMPT.format(
        title=document["title"], before=content[max(0, start - CONTEXT_BEFORE_CHARS):start] or "(start of the document)",
        passage=passage, after=content[end:end + CONTEXT_AFTER_CHARS] or "(end of the document)", instruction=instruction.strip())
    model = services.settings.router.fast_model if services.router else services.settings.ollama.default_model
    reply = await services.ollama.chat(model, [{"role": "user", "content": prompt}], think=False,
                                       options={"temperature": 0.4, "num_predict": 4096})
    rewritten = (reply.get("content") or "").strip()
    rewritten = re.sub(r"^<<<PASSAGE>>>\s*|\s*<<<END PASSAGE>>>$", "", rewritten).strip()
    if not rewritten:
        raise CanvasEditError(msg("The model returned no text"))
    # Keep the surrounding whitespace of the original passage (so paragraphs do not get glued together)
    leading = passage[:len(passage) - len(passage.lstrip())]
    trailing = passage[len(passage.rstrip()):]
    return content[:start] + leading + rewritten + trailing + content[end:]


async def export_document(services: "EngineServices", document: dict[str, Any], fmt: str) -> Path:
    """Creates the file in the conversation workspace and returns its path."""
    from engine.agents.loop.invoke import ORIGIN_API, invoke_tool
    from engine.tools.framework.base import ToolContext
    from engine.tools.files.documents import CreateDocumentTool

    if fmt not in EXPORT_FORMATS:
        raise CanvasEditError(msg("Unsupported format: {format}", format=fmt))

    async def no_events(event) -> None:
        return None

    context = ToolContext(conversation_id=document["conversation_id"], model_name="", services=services, emit=no_events,
                          user_id=document["user_id"])
    stem = re.sub(r"[^\w\-]+", "_", document["title"]).strip("_") or "document"
    tool = CreateDocumentTool()          # the one path of the calls from outside a turn (engine/agents/loop/invoke.py)
    result = await invoke_tool(services, context, tool.name, {"markdown": document["content"], "filename": stem,
                                                              "formats": [fmt], "title": document["title"]},
                               ORIGIN_API, tool=tool)
    if not result.files:
        raise CanvasEditError(result.output[-400:])
    return result.files[0]
