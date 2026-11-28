"""A tool called by name that exists but was not offered (agent.enable_named_tools; the 2026-10-25 scan of the
owner's chats: analyze_image, locate_me, listen, hardware_sensors, run_shell, edit_file, six times "not available")."""

from __future__ import annotations

import asyncio

import pytest

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.tools.framework.base import Tool, ToolResult
from tests.support.reliability_chat import MODEL, call_chunk, drain, final_chunk, offline


class WhereTool(Tool):
    name = "where_am_i_test"
    description = "Where the computer is"
    input_schema = {"type": "object", "properties": {}, "required": []}

    def __init__(self):
        self.runs = 0

    async def run(self, arguments, context):
        self.runs += 1
        return ToolResult(output="Oxford, UK")


@pytest.mark.parametrize("on", [True, False])
def test_a_tool_called_by_name_and_not_offered(services, on):
    tool = WhereTool()
    services.tools.register(tool)
    services.permissions.set_policy(tool.name, "auto")
    services.settings.agent.enable_named_tools = on
    scripted = offline(services, [[call_chunk(tool.name, {})], [final_chunk("Sei a Oxford.")]], [])  # not offered
    chat = services.conversations.create_conversation(model=MODEL)
    asyncio.run(drain(ChatRunner(services).stream_turn(ChatTurnRequest(
        conversation_id=chat["id"], message="dove sono?", model=MODEL, language="it"))))
    results = [m["content"] for m in services.conversations.list_messages(chat["id"]) if m["role"] == "tool"]
    assert tool.runs == (1 if on else 0)
    assert ("Oxford, UK" in results[0]) if on else ("not available" in results[0])
    assert scripted.calls
