"""
Discovery agrees with the run-time permissions (engine/tools/framework/access_guard.py unavailable_reason, audit
2026-10-14 item 9): find_tools never answers "Tools enabled" with a tool the turn would refuse (a network user and an
owner-only tool, plan mode and a writing tool), the loop never enables one, and the owner's turn is unchanged.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.tools.framework.access_guard import check_restricted_call, unavailable_reason
from engine.tools.framework.base import ToolContext
from engine.tools.orchestration.turn_control import FindToolsTool


def _context(services, **fields) -> ToolContext:
    async def emit(event):
        return None

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit, **fields)


def _network_user(services) -> ToolContext:
    return _context(services, restricted=True, computer_access=False, user_id="guest-1")


def _find(services, context, query: str):
    return asyncio.run(FindToolsTool().run({"query": query}, context))


def test_a_network_user_is_never_promised_an_owner_only_tool(services):
    context = _network_user(services)
    assert services.tools.get("camera_list").owner_only
    result = _find(services, context, "security cameras camera_list")
    assert "camera_list" not in (result.enable_tools or []) and "camera_list" not in result.output
    refusal = asyncio.run(check_restricted_call(services.tools.get("camera_list"), {}, context))
    assert refusal == "the tool camera_list is reserved to the owner of this computer"     # run time: unchanged


def test_the_owner_still_finds_it(services):
    result = _find(services, _context(services), "security cameras camera_list")
    assert "camera_list" in result.enable_tools and result.output.startswith("Tools enabled")


def test_discovery_and_run_time_use_one_policy_for_network_users(services):
    context = _network_user(services)
    for tool in services.tools.all():
        at_run_time = asyncio.run(check_restricted_call(tool, {}, context))
        if at_run_time is not None and not at_run_time.startswith("path not allowed"):
            assert unavailable_reason(tool, context) is not None, tool.name
        if unavailable_reason(tool, context) is None:
            assert at_run_time is None, tool.name


def test_plan_mode_lists_only_what_it_can_run(services):
    result = _find(services, _context(services, plan_mode=True), "write edit file patch")
    found = [services.tools.get(name) for name in result.enable_tools or []]
    assert found and all(tool.read_only or tool.plan_safe for tool in found)
    assert "write_file" not in result.output and "apply_patch" not in result.output


def test_the_loop_never_enables_an_unavailable_tool(services):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript

    context = _network_user(services)
    model = SimpleNamespace(name="m", has_tools=True, has_thinking=False, has_vision=False)

    async def prompt():
        return "system"

    loop = AgentLoop(services, AgentConfig(model=model, tools=[services.tools.get("web_search")]),
                     EphemeralTranscript("task", 4096), context, prompt)
    loop._enable_tools(["camera_list", "fetch_webpage"])
    assert "fetch_webpage" in context.active_tools and "camera_list" not in context.active_tools
