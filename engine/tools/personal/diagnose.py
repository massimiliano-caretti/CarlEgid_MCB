"""
diagnose_turn (SG-3): "why did it come out wrong?" answered from the record of the turn that made it, not guessed.

Read-only: the digest of one past turn of the user's OWN chats (engine/agents/runs/diagnosis): the request, the model
calls, each tool call with its arguments and the important part of its result, refusals and their fixes, the visual
check's verdicts, the log lines of that turn, the files made (size, length) and the work files a tool declares as
diagnostic (Tool.diagnostic_files), with the findings code can check by itself first and the short method the model
follows (it is in the result, so it costs nothing on any other turn). Another user's chat is never read: by name or
id it is "not found", like the chat history (a network user sees only their own).

Offered only when the request is about something that went wrong (keyword-only: tool_selector/request_words.py),
never as a semantic extra, so an ordinary turn's prompt is unchanged. The digest is bounded (about 1800 tokens, at
most MAX_CONTEXT_SHARE of the model's context, never under 400) and masked (secrets).
"""

from __future__ import annotations

import asyncio
import logging

from engine.core.i18n import msg
from engine.core.service_views import ToolTurn
from engine.tools.framework.base import ERROR_INVALID_INPUT, PermissionPlan, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

logger = logging.getLogger(__name__)

TOOL_NAME = "diagnose_turn"
MAX_CONTEXT_SHARE = 0.3          # a digest never takes more than this share of the model's context


class DiagnoseTurnTool(Tool):
    name = TOOL_NAME
    group = "memory"
    read_only = True
    keyword_only = True
    description = ("Why a past turn came out wrong: its record (request, tool calls with arguments and results, "
                   "refusals, checks, log lines, files made, work files). The user's own chats only.")
    input_schema = {
        "type": "object",
        "properties": {
            "about": {"type": "string", "description": "What came out wrong, in the user's words"},
            "turns_back": {"type": "integer", "description": "1 = the previous turn"},
            "chat": {"type": "string", "description": "Another of the user's chats, by name"},
        },
    }
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    def permission_plan(self, arguments: dict, context: ToolContext) -> PermissionPlan | None:
        return PermissionPlan(skip=True)                 # it reads the user's own chats only: no dialog

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.agents.runs.diagnosis import DEFAULT_MAX_TOKENS, diagnose
        from engine.agents.runs.diagnosis.digest import Sources

        services: ToolTurn = context.services            # the chat, the toolbox (task_store read when present)
        conversations = getattr(services, "conversations", None)
        if conversations is None:
            return ToolResult.failure("the chat history is not available")
        try:
            back = int(arguments["turns_back"]) if arguments.get("turns_back") not in (None, "") else None
        except (TypeError, ValueError):
            return ToolResult.failure("turns_back must be a whole number (1 = the previous turn)", ERROR_INVALID_INPUT)
        tools = getattr(services, "tools", None)
        sources = Sources(conversations=conversations, settings=getattr(services, "settings", None),
                          database=getattr(services, "database", None), task_store=getattr(services, "task_store", None),
                          tool_lookup=tools.get if tools is not None else None)
        await context.status(msg("Reading the record of that turn"))
        try:
            found = await asyncio.to_thread(
                diagnose, sources, context.user_id, context.conversation_id, about=str(arguments.get("about") or ""),
                turns_back=back, chat=str(arguments.get("chat") or ""),
                max_tokens=_budget(context, DEFAULT_MAX_TOKENS))
        except Exception as exc:                         # a diagnosis must never break the turn
            logger.warning("Diagnosis failed: %s", exc)
            return ToolResult.failure(f"the record could not be read ({type(exc).__name__})")
        logger.info("Diagnosis of turn %s: %d findings, %d tokens, %.0f ms", found.turn, len(found.findings),
                    found.tokens, found.elapsed_ms)
        if not found.ok:
            return ToolResult.failure(found.text)
        # EV-2: the cause class and the offer to pin the turn as a regression case, a card for the user only (the
        # model's text is unchanged); nothing is pinned unless the user clicks, and a temporary chat is never offered
        from engine.agents.runs.diagnosis.cause import offer_card
        diagnosed = conversations.get_conversation(found.chat_id) if found.chat_id else None
        card = offer_card(found.chat_id, found.message_id, found.turn, found.request, found.cause) \
            if found.cause is not None and diagnosed and not diagnosed.get("temporary") else None
        return ToolResult(found.text, cards=[card] if card else None)


def _budget(context: ToolContext, default: int) -> int:
    """The digest's size: the default, at most MAX_CONTEXT_SHARE of the model's planned context."""
    try:
        from engine.tools.files.files import planned_context_tokens

        tokens = planned_context_tokens(context)
    except Exception:
        tokens = 0
    return min(default, int(tokens * MAX_CONTEXT_SHARE)) if tokens else default
