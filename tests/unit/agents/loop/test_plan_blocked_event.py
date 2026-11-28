"""
A change refused by the chat's "Plan first" switch is marked on its tool_result event (blocked: "plan_mode"): the
clients offer to turn the mode off and go on (the VS Code card "Plan mode is on", integrations/vscode-carlegid).

The real case of 2026-11-17 (chat 00000000..., trace 20261117-104759_1a00ac): the switch was left on, the owner asked
"make the app work", MainProfile tried install_package then edit_file, both refused, and the turn ended with nothing changed;
nothing on screen said why or how to get out of plan mode.

Through the real ChatRunner with a scripted model and a fake writing tool:
  - plan mode on: the refused call's tool_result carries blocked "plan_mode";
  - plan mode off: the same call runs, no blocked field.
"""

from __future__ import annotations

import asyncio

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.tools.framework.base import Tool, ToolResult
from tests.support.reliability_chat import MODEL, call_chunk, drain, final_chunk, offline


class FakeWriteTool(Tool):
    name = "fake_write"
    description = "Writes a file"
    input_schema = {"type": "object", "properties": {"path": {"type": "string"}}, "required": []}
    read_only = False

    async def run(self, arguments, context):
        return ToolResult(output="written")


def _results(services, plan_mode):
    services.permissions.set_policy(FakeWriteTool.name, "auto")
    tool = FakeWriteTool()
    if services.tools.get(tool.name) is None:
        services.tools.register(tool)
    offline(services, [[call_chunk(FakeWriteTool.name, {"path": "a.py"})], [final_chunk("Done.")],
                       [final_chunk("Done.")]], [tool])
    chat = services.conversations.create_conversation(model=MODEL)

    async def main():
        return await drain(ChatRunner(services).stream_turn(ChatTurnRequest(
            conversation_id=chat["id"], message="make the app work", model=MODEL, verification="light",
            plan_mode=plan_mode)))

    return [event for event in asyncio.run(main())
            if event["type"] == "tool_result" and event["name"] == FakeWriteTool.name]


def test_a_change_refused_by_plan_mode_is_marked_for_the_clients(services):
    results = _results(services, plan_mode=True)
    assert results and not results[0]["ok"]
    assert results[0]["blocked"] == "plan_mode"


def test_outside_plan_mode_nothing_is_marked(services):
    results = _results(services, plan_mode=False)
    assert results and results[0]["ok"]
    assert "blocked" not in results[0]
