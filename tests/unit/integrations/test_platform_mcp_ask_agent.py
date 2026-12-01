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
    assert set(described["inputSchema"]["properties"]) == {"agent", "task", "describe", "background"}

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


# --------------------------------------------------------------------------- #
# Background runs: the job handle, ask_agent_status, ask_agent_stop (the 2026-07-28 task, 2026-12-01)
# --------------------------------------------------------------------------- #

@pytest.fixture()
def jobs():
    mcp_agents._JOBS.clear()
    yield mcp_agents._JOBS
    mcp_agents._JOBS.clear()


def _valid(schema, value):
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(value, schema)
    return True


def test_companions_and_the_job_table_come_with_ask_agent(services, agents):
    assert not set(mcp_agents.COMPANIONS) & set(mcp_server.exposed_tools(services))      # off: none of them
    _options(services, ask_agent=True)
    offered = mcp_server.exposed_tools(services)
    assert set(mcp_agents.TOOL_NAMES) <= set(offered)
    assert mcp_server.jobs(offered)["ask_agent"] == {
        "operations": [], "prefix": mcp_agents.JOB_PREFIX, "background": "background",
        "status": {"tool": "ask_agent_status", "operation": ""}, "cancel": {"tool": "ask_agent_stop", "operation": ""}}
    described = {t["name"]: t for t in mcp_server.describe(offered)}
    assert described["ask_agent_status"]["annotations"]["readOnlyHint"] is True
    assert described["ask_agent_stop"]["annotations"] == {"readOnlyHint": False, "destructiveHint": False,
                                                          "idempotentHint": True, "openWorldHint": False}
    assert described["ask_agent_status"]["outputSchema"] == mcp_agents.STATUS_SCHEMA
    assert set(mcp_agents.TOOL_NAMES) <= set(mcp_server.exposed_tools(services, read_only=True))   # a read-only key
    _options(services, ask_agent=True, agents_modifying=["tmcp"])        # ask_agent may change files: not read-only
    assert not set(mcp_agents.TOOL_NAMES) & set(mcp_server.exposed_tools(services, read_only=True))


def test_background_run_answers_a_job_then_the_agents_own_result(services, agents, jobs, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    conversation = _chat(services, project)
    _options(services, ask_agent=True)
    services.permissions.set_policy("tmcp_read", "auto")
    fake.scripts = [call("tmcp_read"), {"message": {"content": "The value is 42."}, "done": True}]
    recorder = Recorder()

    async def scenario():
        started = await mcp_server.run_call(services, conversation, None, "ask_agent",
                                            {"agent": "tmcp", "task": "read the value", "background": True}, recorder)
        handle = started.structured["job"]
        for _ in range(500):
            status = await mcp_server.run_call(services, conversation, None, "ask_agent_status", {"handle": handle},
                                               recorder)
            if status.structured["task_state"] != "working":
                return started, status
            await asyncio.sleep(0.01)
        raise AssertionError("the background run never ended")

    started, status = asyncio.run(scenario())
    assert started.ok and started.structured["status"] == "started" and started.structured["task_state"] == "working"
    assert started.structured["job"].startswith(mcp_agents.JOB_PREFIX) and len(started.structured["job"]) > 30
    event = mcp_server.result_event("ask_agent", started)
    assert event["job"]["job"] == started.structured["job"] and event["job"]["ttl_s"] == mcp_agents.JOB_TTL_S
    row = status.structured
    # the agent's own status stays its own; where the run is lives in task_state
    assert row["task_state"] == "completed" and row["status"] == "COMPLETE" and row["report"] == "The value is 42."
    assert row["handle"] == started.structured["job"] and row["refused"] == [] and RAN == ["tmcp_read"]
    assert _valid(mcp_agents.STATUS_SCHEMA, row) and _valid(mcp_agents.OUTPUT_SCHEMA, row)
    assert status.output.startswith("[Tmcp] status: COMPLETE") and "The value is 42." in status.output
    (entry,) = services.background_tasks.tasks(conversation["id"])
    assert entry.kind == "agent" and entry.label.startswith("MCP tmcp: read the value")
    assert entry.notify_on_exit is False                 # read through the handle, never a wake of the chat's model
    assert recorder.requests() == []
    assert {e["tool"] for e in services.audit.list(None)} >= {"ask_agent", "ask_agent_status"}


def test_stop_unknown_expired_and_failed_runs(services, agents, jobs, tmp_path, monkeypatch):
    from engine.agents.delegation.outcome import ERROR, STATUS_TEXT, SpecialistOutcome
    from engine.agents.specialists import specialist_runner

    project, *_ = setup(services, tmp_path, monkeypatch)
    conversation = _chat(services, project)
    _options(services, ask_agent=True)
    behaviour = {"mode": "block"}

    async def fake_run(agent, task, context, *args, **kwargs):
        if behaviour["mode"] == "block":
            await asyncio.Event().wait()
        if behaviour["mode"] == "raise":
            raise RuntimeError("the model went away")
        return SpecialistOutcome(agent, "ERROR: no model answered", status=ERROR)

    monkeypatch.setattr(specialist_runner, "run_specialist_outcome", fake_run)
    monkeypatch.setattr(mcp_agents, "MAX_WORKING", 1)

    async def run(name, **arguments):
        return await mcp_server.run_call(services, conversation, None, name, arguments, Recorder())

    async def until_ended(handle):
        for _ in range(300):
            status = await run("ask_agent_status", handle=handle)
            if status.structured["task_state"] != "working":
                return status
            await asyncio.sleep(0.01)
        raise AssertionError("never ended")

    async def scenario():
        out = {}
        started = await run("ask_agent", agent="tmcp", task="wait", background=True)
        handle = started.structured["job"]
        await asyncio.sleep(0.05)
        out["working"] = await run("ask_agent_status", handle=handle)
        out["second"] = await run("ask_agent", agent="tmcp", task="again", background=True)   # MAX_WORKING
        out["stopped"] = await run("ask_agent_stop", handle=handle)
        out["after"] = await run("ask_agent_status", handle=handle)
        out["stopped_again"] = await run("ask_agent_stop", handle=handle)                   # cooperative
        out["unknown"] = await run("ask_agent_status", handle="aaj_nothing")
        behaviour["mode"] = "raise"
        out["raised"] = await until_ended((await run("ask_agent", agent="tmcp", task="x", background=True))
                                          .structured["job"])
        behaviour["mode"] = "error"
        out["error"] = await until_ended((await run("ask_agent", agent="tmcp", task="y", background=True))
                                         .structured["job"])
        mcp_agents._JOBS[handle].expires = 0
        out["expired"] = await run("ask_agent_status", handle=handle)
        return out

    out = asyncio.run(scenario())
    assert out["working"].structured["task_state"] == "working" and out["working"].structured["status"] == "running"
    assert not out["second"].ok and "background runs working already: 1" in out["second"].output
    assert out["stopped"].ok and out["stopped"].structured["task_state"] == "cancelled"
    assert out["stopped"].structured["status"] == "stopped"
    assert out["after"].structured["task_state"] == "cancelled" == out["stopped_again"].structured["task_state"]
    entry = next(t for t in services.background_tasks.tasks(conversation["id"]) if t.label.startswith("MCP tmcp: wait"))
    assert entry.status == "stopped"
    assert not out["unknown"].ok and "unknown job handle" in out["unknown"].output
    assert out["raised"].structured["task_state"] == "failed" and "the model went away" in out["raised"].output
    error = out["error"].structured                       # a run that ended in ERROR: the agent's status kept
    assert error["task_state"] == "failed" and error["status"] == STATUS_TEXT[ERROR]
    assert _valid(mcp_agents.STATUS_SCHEMA, error)
    assert not out["expired"].ok and "expired" in out["expired"].output


def test_ask_agent_task_end_to_end_through_the_real_cli_server(services, agents, jobs, tmp_path, monkeypatch):
    """The real McpServer (2026-07-28, tasks extension declared) in front of the real engine in process."""
    import sys
    import threading
    import time
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "integrations" / "cli"))
    from carlegid_cli import mcp_serve
    from carlegid_cli.mcp_modern import META_CAPABILITIES, META_VERSION, MODERN_VERSION
    from carlegid_cli.mcp_tasks import TASKS_EXTENSION
    from tests.support.mcp_finetune_double import EngineSide

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _options(services, ask_agent=True, agents=["tmcp"])
    services.permissions.set_policy("tmcp_read", "auto")
    services.settings.ollama.default_model = MODEL            # the session's chat has no model of its own
    gate = threading.Event()
    original = ReadTool.run

    async def slow_read(self, arguments, context):          # the run stays working until the test lets it go
        while not gate.is_set():
            await asyncio.sleep(0.01)
        return await original(self, arguments, context)

    monkeypatch.setattr(ReadTool, "run", slow_read)
    fake.scripts = [call("tmcp_read"), {"message": {"content": "The value is 42."}, "done": True}]
    engine = EngineSide(services, plan_mode=False)
    lines: list[dict] = []
    server = mcp_serve.McpServer(lambda: engine, str(project), write=lambda line: lines.append(json.loads(line)),
                                 err=__import__("io").StringIO(), permission_timeout=5)
    meta = {META_VERSION: MODERN_VERSION, META_CAPABILITIES: {"extensions": {TASKS_EXTENSION: {}}}}

    def rpc(request_id, method, params):
        server.handle_line(json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method,
                                       "params": {**params, "_meta": meta}}))
        server.join()
        return next(m for m in lines if m.get("id") == request_id)

    created = rpc(1, "tools/call", {"name": "ask_agent", "arguments": {"agent": "tmcp", "task": "read the value"}})
    assert created["result"]["resultType"] == "task", created
    task_id = created["result"]["taskId"]
    assert task_id.startswith(mcp_agents.JOB_PREFIX) and created["result"]["status"] == "working"
    working = rpc(2, "tasks/get", {"taskId": task_id})["result"]
    assert working["status"] == "working" and "working" in working["statusMessage"], working
    gate.set()
    deadline, request_id = time.monotonic() + 30, 3
    while True:
        task = rpc(request_id, "tasks/get", {"taskId": task_id})["result"]
        if task["status"] != "working" or time.monotonic() > deadline:
            break
        request_id += 1
        time.sleep(0.05)
    assert task["status"] == "completed" and task["result"]["isError"] is False
    content = task["result"]["structuredContent"]
    assert content["status"] == "COMPLETE" and content["task_state"] == "completed"
    assert content["report"] == "The value is 42." and RAN == ["tmcp_read"]
    unknown = rpc(99, "tasks/get", {"taskId": mcp_agents.JOB_PREFIX + "nothing"})
    assert unknown["error"]["code"] == -32602
    engine.loop.call_soon_threadsafe(engine.loop.stop)
