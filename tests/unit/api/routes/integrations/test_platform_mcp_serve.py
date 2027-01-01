"""
MCP server mode: which tools are offered (a read-only set by default, a modifying tool only when allowed by name,
never the loop's own tools), every call through the agent loop's permission path (dialogs, the destructive guard and
the deletion guard, audit log), the owner-only routes, and the CLI's JSON-RPC side (version negotiation, permission
dialogs asked with elicitation, a client without elicitation gets a refusal). The real engine and Ollama are never used.
"""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from engine.integrations import mcp_server
from engine.sandbox import core as sb

PROJECT_ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(PROJECT_ROOT / "integrations" / "cli"))

from carlegid_cli import mcp_serve  # noqa: E402
from carlegid_cli.client import EngineError  # noqa: E402


@dataclass
class Recorder:
    """emit() of the call: records the events and answers the permission dialogs like a given client would."""
    services: object
    answer: str | None = None
    events: list = field(default_factory=list)

    async def __call__(self, event):
        self.events.append(event)
        if event.type == "permission_request" and self.answer is not None:
            asyncio.get_running_loop().call_soon(self.services.permissions.resolve, event.data["request_id"], self.answer)

    def requests(self):
        return [e for e in self.events if e.type == "permission_request"]


def _options(services, **values):
    services.settings.integrations["mcp_serve"] = values


@pytest.fixture()
def chat(services, tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    (project / "notes.txt").write_text("my notes\n")
    services.settings.agent.sandbox = "task" if sb.bwrap_works() else "off"
    services.settings.agent.python_executable = Path(sys.executable)
    conversation = {**services.conversations.create_conversation(), "code_folder": str(project)}
    services.checkpoints.begin(conversation["id"], "mcp")
    return services, conversation, project


def _call(services, conversation, name, arguments, recorder):
    return asyncio.run(mcp_server.run_call(services, conversation, None, name, arguments, recorder))


# --------------------------------------------------------------------------- #
# Offered tools
# --------------------------------------------------------------------------- #

def test_default_subset_is_read_only(services):
    offered = mcp_server.exposed_tools(services)
    assert offered and set(offered) <= set(mcp_server.DEFAULT_TOOLS)
    assert all(tool.read_only for tool in offered.values())
    described = {tool["name"]: tool for tool in mcp_server.describe(offered)}
    assert described["read_file"]["inputSchema"]["type"] == "object"
    assert described["read_file"]["annotations"]["readOnlyHint"] is True


def test_modifying_tool_needs_the_explicit_allowance(services):
    _options(services, tools=["read_file", "write_file", "run_shell"])
    assert set(mcp_server.exposed_tools(services)) == {"read_file"}
    _options(services, tools=["read_file", "write_file", "run_shell"], allow_modifying=["write_file"])
    assert set(mcp_server.exposed_tools(services)) == {"read_file", "write_file"}


def test_turn_tools_are_never_offered(services):
    _options(services, tools=["ask_user", "find_tools", "delegate_task", "read_file"],
             allow_modifying=["ask_user", "find_tools", "delegate_task"])
    assert set(mcp_server.exposed_tools(services)) == {"read_file"}


# --------------------------------------------------------------------------- #
# Calls through the permission path
# --------------------------------------------------------------------------- #

def test_read_call_runs_and_is_audited(chat):
    services, conversation, project = chat
    recorder = Recorder(services)
    result = _call(services, conversation, "read_file", {"path": str(project / "notes.txt")}, recorder)
    assert result.ok and "my notes" in result.output
    entries = services.audit.list(None, tool="read_file")
    assert entries and entries[0]["agent"] == mcp_server.AGENT_LABEL


def test_tool_not_offered_is_refused(chat):
    services, conversation, project = chat
    result = _call(services, conversation, "write_file", {"path": str(project / "x.txt"), "content": "x"},
                   Recorder(services))
    assert not result.ok and "not offered" in result.output
    assert not (project / "x.txt").exists()


def test_denied_permission_does_not_run(chat):
    services, conversation, project = chat
    _options(services, tools=["write_file"], allow_modifying=["write_file"])
    outside = project.parent / "outside"
    outside.mkdir()
    recorder = Recorder(services, answer="deny")
    result = _call(services, conversation, "write_file", {"path": str(outside / "made.txt"), "content": "hi"}, recorder)
    assert recorder.requests(), "a write outside the chat's folders is asked to the client"
    assert not result.ok and "DENIED" in result.output
    assert not (outside / "made.txt").exists()
    recorder = Recorder(services, answer="allow_once")
    result = _call(services, conversation, "write_file", {"path": str(outside / "made.txt"), "content": "hi"}, recorder)
    assert result.ok and (outside / "made.txt").read_text() == "hi"


def test_deletion_needs_the_explicit_destructive_confirmation(chat):
    services, conversation, project = chat
    _options(services, tools=["run_shell"], allow_modifying=["run_shell"])
    services.permissions.set_policy("run_shell", "auto")        # even an "auto" policy never covers a delete
    recorder = Recorder(services, answer="allow_once")
    result = _call(services, conversation, "run_shell", {"command": "rm notes.txt"}, recorder)
    assert any(e.data.get("destructive") for e in recorder.requests())
    assert not result.ok and (project / "notes.txt").exists()


def test_project_preset_without_computer_access_is_respected(chat, monkeypatch):
    from types import SimpleNamespace

    from engine.agents.tool_choice import toolbox

    services, conversation, project = chat
    _options(services, tools=["run_shell", "read_file"], allow_modifying=["run_shell"])
    policy = SimpleNamespace(preset=SimpleNamespace(computer_access=False), refusal=lambda tool: None)
    monkeypatch.setattr(toolbox, "policy_for_conversation", lambda services, conversation: policy)
    recorder = Recorder(services, answer="allow_once")
    result = _call(services, conversation, "run_shell", {"command": "echo hi"}, recorder)
    assert not result.ok and "computer access off" in result.output and not recorder.events
    assert _call(services, conversation, "read_file", {"path": str(project / "notes.txt")}, recorder).ok


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

def _register(api, username):
    body = api.post("/api/auth/register", json={"username": username, "password": "secret1234-test-passphrase"}).json()
    return body["user"], {"Authorization": f"Bearer {body['token']}"}


def test_a_client_that_goes_away_stops_the_call_and_leaves_no_task(chat, monkeypatch):
    from engine.api.routes.integrations import mcp_serve as routes_mcp_serve
    from engine.security.auth.access_policy import Access

    services, conversation, _ = chat
    cancelled = []

    async def endless_call(services_, conversation_, user_id, name, arguments, emit, **_):
        try:
            await asyncio.Event().wait()                      # a dialog nobody answers
        finally:
            cancelled.append(name)

    monkeypatch.setattr(routes_mcp_serve.mcp_server, "run_call", endless_call)

    async def scenario():
        body = routes_mcp_serve.CallBody(conversation_id=conversation["id"], name="read_file")
        response = await routes_mcp_serve.call_tool(body, Access(user=None, local=True), services)
        reading = asyncio.create_task(response.body_iterator.__anext__())
        await asyncio.sleep(0.05)
        reading.cancel()                                     # the client closed the connection
        with pytest.raises(asyncio.CancelledError):
            await reading
        await asyncio.sleep(0)
        return [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]

    assert asyncio.run(scenario()) == [] and cancelled == ["read_file"]


def test_routes_owner_only_and_per_chat(isolated_settings, tmp_path):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    (tmp_path / "a.txt").write_text("hello from a file\n")
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as local:
        _, boss = _register(local, "boss")
        _, member = _register(local, "member")
        assert {t["name"] for t in local.get("/api/mcp-serve/tools", headers=boss).json()["tools"]} \
            <= set(mcp_server.DEFAULT_TOOLS)
        mine = local.post("/api/conversations", json={}, headers=boss).json()["id"]
        theirs = local.post("/api/conversations", json={}, headers=member).json()["id"]
        response = local.post("/api/mcp-serve/call", headers=boss, json={
            "conversation_id": mine, "name": "read_file", "arguments": {"path": str(tmp_path / "a.txt")}})
        assert response.status_code == 200 and "hello from a file" in response.text and '"done"' in response.text
        other = local.post("/api/mcp-serve/call", headers=boss, json={
            "conversation_id": theirs, "name": "read_file", "arguments": {"path": str(tmp_path / "a.txt")}})
        assert other.status_code == 404                     # another user's chat is not reachable
    with TestClient(create_app(), client=("192.168.1.50", 50000)) as lan:
        assert lan.get("/api/mcp-serve/tools", headers=member).status_code == 403
        assert lan.post("/api/mcp-serve/call", headers=member, json={
            "conversation_id": theirs, "name": "read_file", "arguments": {}}).status_code == 403


# --------------------------------------------------------------------------- #
# CLI side: JSON-RPC over stdio
# --------------------------------------------------------------------------- #

class FakeClient:
    """The engine as the CLI sees it: one tool, one call that asks a permission."""

    def __init__(self, ask: bool = True, destructive: bool = False):
        self.ask, self.destructive = ask, destructive
        self.decisions: list[tuple[str, str]] = []
        self.calls: list[dict] = []
        self.created = 0

    def get(self, path):
        assert path == "/api/mcp-serve/tools"
        return {"tools": [{"name": "read_file", "description": "Reads", "inputSchema": {"type": "object"},
                           "annotations": {"readOnlyHint": True}}]}

    def list_projects(self):
        return []

    def create_conversation(self, model=None, project_id=None):
        self.created += 1
        return {"id": "c1"}

    def set_code_folder(self, conversation_id, folder):
        return {}

    def patch(self, path, body):
        if body.get("title") == "MCP":
            raise EngineError(500, "no")
        return {}

    def resolve_permission(self, request_id, decision):
        self.decisions.append((request_id, decision))

    def stream_chat(self, body, path="/api/chat"):
        assert path == "/api/mcp-serve/call"
        self.calls.append(body)
        if self.ask:
            event = {"type": "permission_request", "request_id": "r1", "tool": body["name"], "summary": "Run it?"}
            if self.destructive:
                event["destructive"] = {"items": [{"title": "Deletes notes.txt", "lines": ["notes.txt"]}]}
            yield event
        allowed = not self.ask or (self.decisions and self.decisions[-1][1] != "deny")
        yield {"type": "tool_result", "ok": bool(allowed), "output": "done" if allowed else "ERROR: DENIED",
               "files": []}
        yield {"type": "done"}


class Wire:
    """The MCP client: collects what the server writes and answers its elicitation requests."""

    def __init__(self, answer):
        self.lines: list[dict] = []
        self.answer = answer
        self.server = None

    def write(self, line: str) -> None:
        import json
        message = json.loads(line)
        self.lines.append(message)
        if message.get("method") == "elicitation/create" and self.answer is not None:
            reply = {"jsonrpc": "2.0", "id": message["id"], "result": self.answer(message["params"])}
            import threading
            threading.Thread(target=self.server.handle_line, args=(json.dumps(reply),)).start()

    def result(self, request_id):
        return next(m for m in self.lines if m.get("id") == request_id and "method" not in m)


def _server(client, answer=None, timeout=5.0):
    import io
    wire = Wire(answer)
    server = mcp_serve.McpServer(lambda: client, "/tmp", write=wire.write, err=io.StringIO(),
                                 permission_timeout=timeout)
    wire.server = server
    return server, wire


def _rpc(server, request_id, method, params):
    import json
    server.handle_line(json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}))
    server.join()


def test_initialize_negotiates_the_version_and_lists_tools():
    server, wire = _server(FakeClient())
    _rpc(server, 1, "initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "x"}})
    result = wire.result(1)["result"]
    assert result["protocolVersion"] == "2024-11-05" and "tools" in result["capabilities"]
    _rpc(server, 2, "tools/list", {})
    (tool,) = wire.result(2)["result"]["tools"]
    assert tool["name"] == "read_file" and "annotations" not in tool       # not in the 2024-11-05 schema
    _rpc(server, 3, "initialize", {"protocolVersion": "1999-01-01", "capabilities": {}})
    assert wire.result(3)["result"]["protocolVersion"] == mcp_serve.LATEST_VERSION
    _rpc(server, 4, "ping", {})
    assert wire.result(4)["result"] == {}
    _rpc(server, 5, "completion/complete", {})
    assert wire.result(5)["error"]["code"] == -32601


def test_permission_is_asked_with_elicitation():
    client = FakeClient()
    asked = []

    def accept(params):
        asked.append(params)
        return {"action": "accept", "content": {"decision": "allow_once"}}
    server, wire = _server(client, accept)
    _rpc(server, 1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {"elicitation": {}},
                                   "clientInfo": {"name": "Editor"}})
    _rpc(server, 2, "tools/call", {"name": "read_file", "arguments": {"path": "a"}})
    result = wire.result(2)["result"]
    assert result == {"content": [{"type": "text", "text": "done"}], "isError": False}
    assert client.decisions == [("r1", "allow_once")]
    assert "Run it?" in asked[0]["message"]
    assert asked[0]["requestedSchema"]["properties"]["decision"]["enum"] == ["allow_once", "allow_always", "deny"]
    _rpc(server, 3, "tools/call", {"name": "read_file", "arguments": {}})
    assert client.created == 1                                  # one CarlEgid chat per session


def test_destructive_choice_offers_only_yes_or_no_and_decline_is_a_refusal():
    client = FakeClient(destructive=True)
    seen = []

    def decline(params):
        seen.append(params)
        return {"action": "decline"}
    server, wire = _server(client, decline)
    _rpc(server, 1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {"elicitation": {}}})
    _rpc(server, 2, "tools/call", {"name": "read_file", "arguments": {}})
    assert seen[0]["requestedSchema"]["properties"]["decision"]["enum"] == ["confirm_destructive", "deny"]
    assert "Deletes notes.txt" in seen[0]["message"]
    assert client.decisions == [("r1", "deny")] and wire.result(2)["result"]["isError"] is True


def test_client_without_elicitation_is_refused_and_silence_too():
    client = FakeClient()
    server, wire = _server(client)
    _rpc(server, 1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
    _rpc(server, 2, "tools/call", {"name": "read_file", "arguments": {}})
    assert client.decisions == [("r1", "deny")]
    assert not any(m.get("method") == "elicitation/create" for m in wire.lines)

    silent = FakeClient()
    server, wire = _server(silent, answer=None, timeout=0.2)
    _rpc(server, 1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {"elicitation": {}}})
    _rpc(server, 2, "tools/call", {"name": "read_file", "arguments": {}})
    assert silent.decisions == [("r1", "deny")]


def test_invalid_call_parameters():
    server, wire = _server(FakeClient(ask=False))
    _rpc(server, 1, "tools/call", {"arguments": {}})
    assert wire.result(1)["error"]["code"] == -32602
    _rpc(server, 2, "tools/call", {"name": "read_file", "arguments": [1]})
    assert wire.result(2)["error"]["code"] == -32602


def test_cli_parser_has_the_command():
    from carlegid_cli.app import build_parser

    args = build_parser().parse_args(["mcp-serve", "--folder", "/tmp"])
    assert args.command == "mcp-serve" and args.folder == "/tmp"


def test_ask_agent_reaches_the_owner_route_only_when_turned_on(services):
    from engine.api.routes.integrations import mcp_serve as routes_mcp_serve
    from engine.security.auth.access_policy import Access

    def listed():
        tools = asyncio.run(routes_mcp_serve.offered_tools(Access(user=None, local=True), services))["tools"]
        return {tool["name"] for tool in tools}

    assert "ask_agent" not in listed()                         # off by default
    _options(services, ask_agent=True)
    assert "ask_agent" in listed()
