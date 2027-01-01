"""
(c) One call from outside a model's turn through engine/agents/loop/invoke.invoke_tool: the strict argument check
(the ONE normalised dict), the user's path rules, the structured-result check and an audit row labelled with the
origin. A scheduler job or an API route calls it exactly like this.
"""

from __future__ import annotations

from engine.agents.loop.invoke import ORIGIN_API, invoke_tool
from engine.tools.framework.base import ToolContext, ToolResult


def context_for(services, conversation_id: str) -> ToolContext:
    """The ToolContext of a call with no model and nobody watching a stream."""
    async def emit(event):
        return None
    return ToolContext(conversation_id=conversation_id, model_name="", services=services, emit=emit)


async def convert_from_an_api_route(services, conversation_id: str, arguments: dict) -> ToolResult:
    """What an owner's button would run: the registered example_units tool, origin "api"."""
    return await invoke_tool(services, context_for(services, conversation_id), "example_units", arguments, ORIGIN_API)
