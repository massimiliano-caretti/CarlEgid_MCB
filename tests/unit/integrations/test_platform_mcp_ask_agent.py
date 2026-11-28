"""
ask_agent over MCP (engine/integrations/mcp_agents.py): off by default (the offered tools are unchanged), the agent
list comes from the registry (turned-off agents and the `agents` filter respected), runs are read-only unless the
agent is named in agents_modifying, no nested delegation, and no dialog is ever shown: a permission request, a
destructive confirmation or the OK to an online service is refused at once, never sent to the client, never
remembered as the user's choice. The scripted model of the tests is used; Ollama never.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.core import stream_events
from engine.integrations import mcp_agents, mcp_server
from engine.tools.framework.base import ERROR_INVALID_INPUT, Tool, ToolResult
from tests.unit.agents.chat.test_agents_turns import setup
from tests.unit.agents.chat.test_workflow_examples import MODEL, call

RAN: list[str] = []


class ReadTool(Tool):
    name = "tmcp_read"
    description = "Reads the test value"
    input_schema = {"type": "object", "properties": {}}
    read_only = True

    async def run(self, arguments, context):
        RAN.append(self.name)
        return ToolResult("value: 42")


class WriteTool(Tool):
    name = "tmcp_write"
    description = "Changes the test value"
    input_schema = {"type": "object", "properties": {}}
    read_only = False

    async def run(self, arguments, context):
        RAN.append(self.name)
        return ToolResult("changed")


class OnlineTool(Tool):
    name = "tmcp_online"
    description = "Asks an online service"
    input_schema = {"type": "object", "properties": {}}
    read_only = True

    async def run(self, arguments, context):
        from engine.domains.framework.online import ensure_online
        from engine.domains.framework.spec import OnlineService

        refusal = await ensure_online(context, OnlineService("tmcp_cloud", "Test cloud", "test lookups"))
        if refusal:
            return ToolResult.failure(refusal)
        RAN.append(self.name)
        return ToolResult("online answer")


def _agent(name, **fields):
    from engine.domains.framework.spec import DomainAgent

    return DomainAgent(name=name, label=name.title(), description=f"{name} test agent", triggers=(f"zz{name}zz",),
                       **fields)


@pytest.fixture()
def agents():
    from engine.domains.framework import registry

    RAN.clear()
    registry.register(_agent("tmcp", agent_tools=(ReadTool, WriteTool, OnlineTool), can_call=("thelpmcp",)))
    registry.register(_agent("thelpmcp"))
    yield
    registry.unregister("tmcp")
    registry.unregister("thelpmcp")


def _options(services, **values):
    services.settings.integrations["mcp_serve"] = values


class Recorder:
    def __init__(self):
        self.events = []

    async def __call__(self, event):
        self.events.append(event)

    def requests(self):
        return [e for e in self.events if e.type == "permission_request"]


def _chat(services, project):
    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    return {**services.conversations.get_conversation(conversation["id"]), "code_folder": str(project)}


def _ask(services, conversation, recorder, **arguments):
    return asyncio.run(mcp_server.run_call(services, conversation, None, "ask_agent", arguments, recorder))


# --------------------------------------------------------------------------- #
# Offering
# --------------------------------------------------------------------------- #

def test_off_by_default_the_offered_tools_are_unchanged(services, agents):
    offered = mcp_server.exposed_tools(services)
    assert "ask_agent" not in offered and set(offered) <= set(mcp_server.DEFAULT_TOOLS)
    _options(services, tools=["read_file"])
    assert set(mcp_server.exposed_tools(services)) == {"read_file"}
    _options(services, ask_agent=False, agents=["tmcp"])
    assert "ask_agent" not in mcp_server.exposed_tools(services)


def test_agent_list_comes_from_the_registry(services, agents):
    from engine.domains.framework import registry

    _options(services, ask_agent=True)
    tool = mcp_server.exposed_tools(services)["ask_agent"]
    names = tool.input_schema["properties"]["agent"]["enum"]
    assert names == [agent.name for agent in registry.active_agents(services.settings, restricted=False)]
    # One compact line per agent from its descriptor: read-only here (not in agents_modifying), no network tool
    assert "tmcp" in names and "- tmcp: tmcp test agent [read-only]" in tool.description
    described = {t["name"]: t for t in mcp_server.describe(mcp_server.exposed_tools(services))}["ask_agent"]
    assert described["annotations"]["readOnlyHint"] is True and described["inputSchema"]["required"] == ["agent"]
    assert set(described["inputSchema"]["properties"]) == {"agent", "task", "describe"}

    services.settings.agent.domain_agents_disabled = ["tmcp"]
    assert "tmcp" not in mcp_server.exposed_tools(services)["ask_agent"].input_schema["properties"]["agent"]["enum"]
    services.settings.agent.domain_agents_disabled = []
    _options(services, ask_agent=True, agents=["tmcp", "ghost"], agents_modifying=["tmcp"])
    tool = mcp_server.exposed_tools(services)["ask_agent"]
    assert tool.input_schema["properties"]["agent"]["enum"] == ["tmcp"] and tool.read_only is False
    assert "- tmcp: tmcp test agent [can change files/data]" in tool.description
    _options(services, ask_agent=True, agents=["ghost"])
    assert "ask_agent" not in mcp_server.exposed_tools(services)      # nothing to offer: no tool
    services.settings.agent.domain_agents = False
    _options(services, ask_agent=True)
    assert "ask_agent" not in mcp_server.exposed_tools(services)


def test_the_description_is_compact_and_names_no_internal_tool(services, agents):
    """Every active agent: one line, never its tools' names (the MCP client has none of them)."""
    import re

    from engine.domains.framework import registry

    _options(services, ask_agent=True)
    tool = mcp_server.exposed_tools(services)["ask_agent"]
    agents_listed = registry.active_agents(services.settings, restricted=False)
    lines = [line for line in tool.description.splitlines() if line.startswith("- ")]
    assert len(lines) == len(agents_listed)
    assert all(len(line) <= 220 and "…" not in line for line in lines)
    internal = {name for name in (t.name for t in services.tools.all()) if "_" in name}
    for agent in agents_listed:
        internal |= set(registry.declared_tool_names(agent))
    words = set(re.findall(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+", tool.description))
    assert not words & internal, words & internal


def test_describe_returns_the_full_description_without_running(services, agents, tmp_path, monkeypatch):
    project, *_ = setup(services, tmp_path, monkeypatch)
    conversation = _chat(services, project)
    _options(services, ask_agent=True, agents=["tmcp"])
    result = _ask(services, conversation, Recorder(), agent="tmcp", describe=True)
    assert result.ok and not RAN
    assert result.output.startswith("tmcp (Tmcp): tmcp test agent")
    assert "tmcp_write" in result.output and "READ-ONLY" in result.output     # it may not write through MCP here
    assert "Network:" in result.output
    _options(services, ask_agent=True, agents=["tmcp"], agents_modifying=["tmcp"])
    result = _ask(services, conversation, Recorder(), agent="tmcp", describe=True)
    assert result.ok and "READ-ONLY" not in result.output and not RAN


def test_bad_calls_are_refused(services, agents, tmp_path, monkeypatch):
    project, *_ = setup(services, tmp_path, monkeypatch)
    conversation = _chat(services, project)
    _options(services, ask_agent=True, agents=["tmcp"])
    result = _ask(services, conversation, Recorder(), agent="thelpmcp", task="x")
    # the loop's one strict check, before the agent is looked up: the enum of the offered agents
    assert not result.ok and result.error_kind == ERROR_INVALID_INPUT
    assert "`agent` must be one of: tmcp" in result.output
    result = _ask(services, conversation, Recorder(), agent="tmcp", task="  ")
    assert not result.ok and "non-empty" in result.output
    _options(services)
    result = _ask(services, conversation, Recorder(), agent="tmcp", task="x")
    assert not result.ok and "not offered" in result.output


# --------------------------------------------------------------------------- #
# Runs (scripted model)
# --------------------------------------------------------------------------- #

def test_read_only_run_without_nested_delegation(services, agents, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    conversation = _chat(services, project)
    _options(services, ask_agent=True)
    services.permissions.set_policy("tmcp_read", "auto")          # an agent's auto_tools: no dialog
    fake.scripts = [call("tmcp_read"), call("tmcp_write"), {"message": {"content": "The value is 42."}, "done": True}]
    start = len(seen)
    recorder = Recorder()
    result = _ask(services, conversation, recorder, agent="tmcp", task="read the value")
    tools = seen[start]["tools"]
    assert "tmcp_read" in tools and "tmcp_write" not in tools and "delegate_task" not in tools
    assert result.ok and "The value is 42." in result.output and "status: COMPLETE" in result.output
    assert RAN == ["tmcp_read"]                                  # the write was refused by the loop, never run
    first = seen[start]["messages"][1]["content"]
    assert first.startswith(mcp_agents.MCP_NOTE) and "read the value" in first
    assert recorder.requests() == []
    entries = services.audit.list(None, tool="ask_agent")
    assert entries and entries[0]["agent"] == mcp_server.AGENT_LABEL


def test_actions_needing_a_confirmation_are_refused_not_asked(services, agents, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    conversation = _chat(services, project)
    _options(services, ask_agent=True, agents_modifying=["tmcp"])
    services.permissions.set_policy("tmcp_write", "ask")
    fake.scripts = [call("tmcp_write"), {"message": {"content": "I could not change it."}, "done": True}]
    start = len(seen)
    recorder = Recorder()
    result = _ask(services, conversation, recorder, agent="tmcp", task="change the value")
    assert "tmcp_write" in seen[start]["tools"]                  # allowed to modify: the tool is offered...
    assert RAN == []                                             # ...but its dialog was refused
    assert recorder.requests() == [] and not [e for e in recorder.events if e.type == "permission_resolved"]
    assert "Actions refused because they need a confirmation" in result.output and "tmcp_write" in result.output
    assert services.permissions._pending == {} and services.permissions._unanswered == set()
    later = json.dumps(seen[start + 1]["messages"], ensure_ascii=False)
    assert "DENIED" in later or "denied" in later


def test_online_service_without_a_standing_ok_is_refused(services, agents, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    conversation = _chat(services, project)
    _options(services, ask_agent=True)
    services.permissions.set_policy("tmcp_online", "auto")
    fake.scripts = [call("tmcp_online"), {"message": {"content": "The cloud needs the user's OK."}, "done": True}]
    start = len(seen)
    recorder = Recorder()
    result = _ask(services, conversation, recorder, agent="tmcp", task="ask the cloud")
    assert RAN == [] and recorder.requests() == [] and result.ok
    later = json.dumps(seen[start + 1]["messages"], ensure_ascii=False)
    assert "has not allowed it yet" in later


def test_refusing_emit_denies_dialogs_as_unanswered(services):
    from engine.security.permissions.permission_manager import DENIED

    refused: list[str] = []
    forwarded = Recorder()
    emit = mcp_agents.refusing_emit(services, forwarded, refused)

    async def scenario():
        report: dict = {}
        allowed = await services.permissions.request("c1", "write_file", {"path": "x"}, "Write x?", emit,
                                                     always_ask=True, report=report)
        outcome = await services.permissions.confirm_destructive("c1", "run_shell", {"command": "rm x"}, "Delete x?",
                                                                 {"items": []}, emit)
        await emit(stream_events.StreamEvent("status", {"text": "hi"}))
        return allowed, report, outcome

    allowed, report, outcome = asyncio.run(scenario())
    assert allowed is False and report == {"answered": False, "decision": "deny", "by": "stopped"} and outcome == DENIED
    assert refused == ["write_file", "run_shell"]
    assert [e.type for e in forwarded.events] == ["status"]
    assert services.permissions._unanswered == set()


# --------------------------------------------------------------------------- #
# The owner's custom agents (MCP plan block D, 2026-11-28)
# --------------------------------------------------------------------------- #

HOME_AGENT = """---
name: tmcptriage
description: sorts the issues by severity
tools: Read, Write
maxTurns: 3
---
Sort them, the worst first.
"""


def test_custom_agents_are_offered_first_described_and_run_read_only(services, agents, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    folder = tmp_path / "home" / ".claude" / "agents"
    folder.mkdir(parents=True)
    (folder / "tmcptriage.md").write_text(HOME_AGENT, encoding="utf-8")
    (project / "notes.txt").write_text("bug A: crash\n", encoding="utf-8")
    conversation = _chat(services, project)
    _options(services, ask_agent=True)
    tool = mcp_server.exposed_tools(services)["ask_agent"]
    names = tool.input_schema["properties"]["agent"]["enum"]
    assert names[0] == "tmcptriage" and "tmcp" in names and "reviewer" not in names   # no project agent file
    assert "- tmcptriage: sorts the issues by severity [custom agent, read-only]" in tool.description
    described = _ask(services, conversation, Recorder(), agent="tmcptriage", describe=True)
    assert described.ok and "Custom agent (home" in described.output and "READ-ONLY" in described.output
    assert "At most 3 steps" in described.output and "read_file, write_file" in described.output
    assert described.structured["status"] == "described" and described.structured["report"] == described.output

    services.permissions.set_policy("read_file", "auto")
    fake.scripts = [call("read_file", path=str(project / "notes.txt")),
                    {"message": {"content": "A is critical."}, "done": True}]
    start = len(seen)
    recorder = Recorder()
    result = _ask(services, conversation, recorder, agent="tmcptriage", task="sort the bugs")
    tools = seen[start]["tools"]
    assert "read_file" in tools and "write_file" not in tools and "delegate_task" not in tools
    assert result.ok and result.output.startswith("[tmcptriage] status") and "A is critical." in result.output
    assert result.structured == {"agent": "tmcptriage", "status": "COMPLETE", "report": "A is critical.", "files": [],
                                 "refused": []}
    described_tools = {t["name"]: t for t in mcp_server.describe(mcp_server.exposed_tools(services))}
    assert described_tools["ask_agent"]["outputSchema"] == mcp_agents.OUTPUT_SCHEMA
    assert seen[start]["messages"][1]["content"].startswith(mcp_agents.MCP_NOTE)
    assert "Sort them, the worst first." in seen[start]["messages"][0]["content"]
    assert recorder.requests() == []

    _options(services, ask_agent=True, agents=["tmcptriage"], agents_modifying=["tmcptriage"])
    tool = mcp_server.exposed_tools(services)["ask_agent"]
    assert tool.input_schema["properties"]["agent"]["enum"] == ["tmcptriage"] and tool.read_only is False
    services.settings.agent.custom_agents = False
    _options(services, ask_agent=True, agents=["tmcptriage"])
    assert "ask_agent" not in mcp_server.exposed_tools(services)
