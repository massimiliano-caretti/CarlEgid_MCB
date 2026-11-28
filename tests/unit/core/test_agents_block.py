"""
The Agents button (engine/core/platform/agents_block.py): a user blocks the sub-agents of his own turns only, kept
after a restart; the tools that start a sub-agent are neither offered nor run, the composer's arena answers normally,
and the model is told why.
"""

from __future__ import annotations

import asyncio
import stat
from types import SimpleNamespace

import pytest

from engine.core.platform import agents_block


@pytest.fixture()
def state(tmp_path):
    agents_block.configure(tmp_path, owner_id="owner-1")
    yield tmp_path
    agents_block.configure(None)


def test_the_block_is_per_user_and_survives_a_restart(state):
    assert not agents_block.blocked_for("u1")
    assert agents_block.set_blocked("u1", True) is True
    assert agents_block.blocked_for("u1") and not agents_block.blocked_for("u2") and not agents_block.blocked_for(None)
    assert stat.S_IMODE((state / agents_block.FILE_NAME).stat().st_mode) == 0o600
    agents_block.configure(state, owner_id="owner-1")              # a restart: read from the saved file
    assert agents_block.blocked_for("u1")
    assert agents_block.set_blocked(None, True) and agents_block.blocked_for("owner-1")   # no user: the owner
    assert agents_block.set_blocked("u1", False) is False
    assert not agents_block.blocked_for("u1") and agents_block.blocked_for(None)


def test_spawn_tools_are_withheld_and_refused_only_for_the_blocked_user(state):
    tools = [SimpleNamespace(name=name) for name in ("delegate_task", "delegate_parallel", "explore", "arena",
                                                     "team_task", "run_workflow", "run_skill", "read_file", "think")]
    agents_block.set_blocked("u1", True)
    assert [tool.name for tool in agents_block.without_spawn_tools(tools, "u1")] == ["read_file", "think"]
    assert agents_block.without_spawn_tools(tools, "u2") is tools          # another user: unchanged
    refusal = agents_block.refusal("delegate_task", "u1")
    assert "delegate_task refused" in refusal and "Agents button" in refusal and "unblocks" in refusal
    assert agents_block.refusal("read_file", "u1") == "" and agents_block.refusal("delegate_task", "u2") == ""
    assert agents_block.turn_note("u1") == agents_block.TURN_NOTE and agents_block.turn_note("u2") == ""


def test_the_loop_refuses_a_spawn_tool_called_anyway(services):
    """A sub-agent tool that reaches the loop anyway (a hidden tool, find_tools, the harness) is refused, not run."""
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    async def prompt():
        return "system"
    chat = services.conversations.create_conversation()
    context = ToolContext(conversation_id=chat["id"], model_name="m", services=services, emit=emit, user_id="u7")
    model = SimpleNamespace(name="m", has_tools=True, has_thinking=False, has_vision=False)
    loop = AgentLoop(services, AgentConfig(model=model, tools=[services.tools.get("explore")]),
                     EphemeralTranscript("task", 4096), context, prompt)
    agents_block.set_blocked("u7", True)
    try:
        result, refused = asyncio.run(loop._run_tool_safely({"id": "1", "name": "explore",
                                                             "arguments": {"question": "Where is greet defined?"}}))
    finally:
        agents_block.set_blocked("u7", False)
    assert not result.ok and refused and "explore refused" in result.output and "Agents button" in result.output


def test_a_blocked_turn_offers_no_agent_tool_and_tells_the_model_why(services):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from tests.support.reliability_chat import MODEL, SequenceTool, drain, final_chunk, offline

    delegate = SequenceTool("delegate_task", [("done", True)])
    delegate.group = "agents"
    local = SequenceTool("read_file", [("text", True)], read_only=True)
    scripted = offline(services, [[final_chunk("The agents are blocked: press the red Agents button.")]],
                       [delegate, local])
    offered = []
    original = scripted.__call__

    def watching(model, messages, tools=None, think=None, options=None):
        offered.append([tool["function"]["name"] for tool in tools or []])
        return original(model, messages, tools, think, options)
    services.ollama.chat_stream = watching
    agents_block.set_blocked(None, True)
    try:
        events = asyncio.run(drain(ChatRunner(services).stream_turn(ChatTurnRequest(
            conversation_id=None, message="Ask an expert agent to check this.", model=MODEL, language="en"))))
    finally:
        agents_block.set_blocked(None, False)
    assert events[-1]["type"] == "done"
    assert offered and "delegate_task" not in offered[0] and "read_file" in offered[0]
    assert any(agents_block.TURN_NOTE[:60] in str(m.get("content")) for m in scripted.calls[0])


def test_the_composers_arena_answers_normally_when_blocked(state):
    from engine.agents.specialists import arena_turn

    statuses = []

    async def emit(event):
        statuses.append(event)
    request = SimpleNamespace(arena_attempts=3, regenerate=False, edit_message_id=None, resume=False, user_id="u1",
                              restricted=False, computer_access=True)
    runner = SimpleNamespace(_services=SimpleNamespace(settings=None, tools=SimpleNamespace(get=lambda name: None)),
                             _code_folder=lambda conversation: None)
    agents_block.set_blocked("u1", True)
    ran = asyncio.run(arena_turn.run_if_requested(runner, request, {"id": "c1"}, emit))
    assert ran is False and "Agents button" in str(statuses[-1])


def test_the_button_routes_answer_for_the_signed_in_user(state):
    from engine.api.routes.system import network_block as route

    assert asyncio.run(route.agents_block_state(user_id="u5"))["blocked"] is False
    pressed = asyncio.run(route.set_agents_block(route.NetworkBlockBody(blocked=True), user_id="u5"))
    assert pressed == {"blocked": True}
    assert asyncio.run(route.agents_block_state(user_id="u6"))["blocked"] is False
