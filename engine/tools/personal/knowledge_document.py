"""
FEAT-6: read_document, the whole-document mode of the collections beside search_documents' passages: the full
indexed text of ONE document of the chat's scope (its collection, a shared project's folder; a collection's excluded
files never reach its members), at most knowledge.whole_document_chars characters per call, continued with `start`.
A document longer than that is said so with the offset of the rest and the summarize_document alternative.
"""

from __future__ import annotations

import asyncio
from pathlib import PurePath

from engine.knowledge import whole_document
from engine.knowledge.knowledge_index import chat_search_scope
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import ChatMemory

DEFAULT_CHARS = 32_000                     # about 8,000 tokens: fits a 16k context with the conversation


class ReadDocumentTool(Tool):
    name = "read_document"
    read_only = True
    group = "knowledge"
    description = (
        "Reads ONE indexed document of the user IN FULL, in order (search_documents gives excerpts): for a summary, a "
        "review, every item of a list. A long one comes in parts: call again with the `start` it gives."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "File name or part of its path"},
            "start": {"type": "integer", "description": "Character to continue from"},
        },
        "required": ["name"],
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: ChatMemory = context.services
        knowledge = services.knowledge
        conversation = services.conversations.get_conversation(context.conversation_id) if context.conversation_id else None
        owner, only_source, collection_id = chat_search_scope(services, conversation, context.user_id)
        name = str(arguments.get("name") or "").strip()
        files = await asyncio.to_thread(whole_document.matching, knowledge, owner, name, only_source, collection_id,
                                        owner == context.user_id)
        if not files:
            return ToolResult.failure(f"no indexed document matches '{name}' in this chat's documents: "
                                      "list_knowledge_sources shows the indexed folders")
        wanted = name.lower()
        named = [row for row in files if wanted in (PurePath(row["path"]).name.lower(), PurePath(row["path"]).stem.lower())]
        if len(files) > 1 and len(named) != 1:
            listed = "\n".join(f"- {row['path']}" for row in files)
            return ToolResult(f"{len(files)} documents match '{name}'; call again with a more precise name or path:\n"
                              f"{listed}")
        first = files[0] if len(files) == 1 else named[0]
        text = await asyncio.to_thread(whole_document.text_of, knowledge, first["id"])
        if not text:
            return ToolResult.failure(f"{first['path']} has no indexed text (an image, a file under 40 characters, or not indexed yet)")
        limit = int(getattr(services.settings.knowledge, "whole_document_chars", DEFAULT_CHARS) or DEFAULT_CHARS)
        try:
            start = max(0, int(arguments.get("start") or 0))
        except (TypeError, ValueError):
            start = 0
        part, rest = whole_document.page(text, start, limit)
        span = "whole" if start == 0 and rest is None else f"characters {start:,}-{start + len(part):,}"
        header = f"{first['path']} ({len(text):,} characters, {span})"
        footer = ("" if rest is None else
                  f"\n\n[cut at character {rest:,} of {len(text):,}: call read_document again with start={rest} for "
                  "the rest, or summarize_document for a summary of all of it]")
        return ToolResult(f"{header}\n\n{part}{footer}", structured={"path": first["path"], "characters": len(text),
                                                                    "start": start, "next": rest})
