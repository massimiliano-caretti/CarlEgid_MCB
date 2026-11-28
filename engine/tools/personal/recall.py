"""
recall_context: brings back something that left the context window of THIS chat (virtual context,
engine/agents/virtual_context). Read-only; the result is an ordinary tool result, appended at the end of the
conversation like any other (the prompt cache is kept).

  recall_context(id=17)                     exact text of archived item #17 (the number in a placeholder or in
                                            the session index), capped at max_tokens
  recall_context(id=17, query="timeout")    only the parts of item #17 about the query
  recall_context(query="timeout_ms")        best matching parts of everything archived in this chat
"""

from __future__ import annotations

import logging

from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

logger = logging.getLogger(__name__)

DEFAULT_MAX_TOKENS = 2000
HARD_MAX_TOKENS = 8000
# A recall never takes more than this share of the context the model works with
MAX_CONTEXT_SHARE = 0.3


class RecallContextTool(Tool):
    name = "recall_context"
    read_only = True
    group = "memory"
    # max_tokens is also capped at MAX_CONTEXT_SHARE of the model's context (_cap). `id` is a string so that both 17
    # (coerced by the strict check) and '#17' pass: _number() reads either
    description = "Shows again parts of THIS chat that left your context: by id ('omitted' note) and/or query."
    input_schema = {
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "Item number"},
            "query": {"type": "string", "description": "file, symbol, error..."},
            "max_tokens": {"type": "integer", "description": f"100-{HARD_MAX_TOKENS}, clamped"},
        },
        "required": [],
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.agents import virtual_context
        from engine.agents.virtual_context import describe_item, format_hits

        vc = virtual_context.of(context.services)
        if vc is None:
            return ToolResult.failure("the session archive is not available")
        cap = _cap(arguments, context, vc.config.recall_max_tokens)
        query = str(arguments.get("query") or "").strip()
        number = _number(arguments.get("id"))
        cid = context.conversation_id
        if number is None and not query:
            return ToolResult.failure("give the id of an archived item or a query")
        if number is not None:
            item = vc.archive.item(cid, number)
            if item is None:
                return ToolResult.failure(f"no archived item #{number} in this chat (the session index and the "
                                          "'omitted' placeholders give the ids; or search with a query)")
            header = f"[Archived item #{number}: {describe_item(item)}]"
            if query:
                hits = await vc.search(cid, query, top_k=8, item_number=number)
                if hits:
                    text, shown = format_hits(vc.archive, cid, hits, cap, query)
                    vc.mark_recalled(cid, shown)
                    return ToolResult(f"{header}\nParts matching '{query}':\n\n{text}")
            text = item.text
            limit = int(cap * 3.5)
            if len(text) > limit:
                text = (text[:limit] + f"\n[...shown {limit} of {len(item.text)} characters; ask for a part with "
                        f"recall_context(id={number}, query=...)]")
            return ToolResult(f"{header}\n{text}")
        hits = await vc.search(cid, query, top_k=8)
        if not hits:
            return ToolResult(f"Nothing archived in this chat matches '{query}'.")
        text, shown = format_hits(vc.archive, cid, hits, cap, query)
        vc.mark_recalled(cid, shown)
        return ToolResult(f"[From the archive of this chat, best matches for '{query}']\n\n{text}")


def _number(value) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(str(value).strip().lstrip("#"))
    except (TypeError, ValueError):
        return None


def _cap(arguments: dict, context: ToolContext, default: int) -> int:
    try:
        cap = int(arguments.get("max_tokens") or default or DEFAULT_MAX_TOKENS)
    except (TypeError, ValueError):
        cap = default or DEFAULT_MAX_TOKENS
    cap = max(100, min(cap, HARD_MAX_TOKENS))
    try:
        from engine.tools.files.files import planned_context_tokens
        tokens = planned_context_tokens(context)
        if tokens:
            cap = min(cap, max(200, int(tokens * MAX_CONTEXT_SHARE)))
    except Exception as exc:
        logger.debug("Context size not read, recall cap left as is: %s", exc)
    return cap
