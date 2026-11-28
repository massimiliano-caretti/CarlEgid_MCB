"""
`carlegid mcp-serve` (integrations/cli/carlegid_cli/mcp_serve.py) as an MCP server, per protocol version, with an
in-process engine double: the descriptors keep only the fields of the negotiated version, tools/list pages with an
opaque cursor, the error kinds map to JSON-RPC errors or isError results as each version says, structuredContent only
from 2025-06-18, elicitation only from 2025-06-18 (titled enum for 2025-11-25), JSON-RPC batches only with 2025-03-26,
and notifications/cancelled stops the call with no response. The interoperability with the official SDK client is in
test_clients_mcp_interop.py.
"""

from __future__ import annotations

import io
import json
import sys
import threading
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "integrations" / "cli"))

from carlegid_cli import mcp_serve  # noqa: E402

TOOL = {"name": "weather", "title": "Weather", "description": "Weather.", "inputSchema": {"type": "object"},
        "outputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}}


PROMPT = {"name": "prompt-review", "title": "Review", "description": "A review",
          "arguments": [{"name": "file", "required": True}]}


class Engine:
    """The engine as the CLI sees it; `results` maps a tool name to the tool_result event it answers."""

    def __init__(self, tools=None, results=None, ask=False, statuses=()):
        self.tools = tools if tools is not None else [TOOL]
        self.results = results or {}
        self.ask = ask
        self.statuses = statuses                   # status lines the call reports before its result
        self.decisions: list[tuple[str, str]] = []
        self.cancels: list[dict] = []
        self.release = threading.Event()

    def get(self, path):
        if path == "/api/mcp-serve/prompts":
            return {"prompts": [PROMPT]}
        return {"tools": self.tools}

    def list_projects(self):
        return []

    def create_conversation(self, model=None, project_id=None):
        return {"id": "c1"}

    def set_code_folder(self, conversation_id, folder):
        return {}

    def patch(self, path, body):
        return {}

    def post(self, path, body):
        if path == "/api/mcp-serve/prompt":
            from carlegid_cli.client import EngineError
            if body["name"] != PROMPT["name"]:
                raise EngineError(404, "Prompt not found: " + body["name"])
            if not body["arguments"].get("file"):
                raise EngineError(400, "Missing values: file")
            return {"description": "A review", "messages": [{"role": "user", "content": {
                "type": "text", "text": f"Review {body['arguments']['file']}."}}], "extra": "dropped"}
        self.cancels.append(body)
        self.release.set()
        return {"cancelled": True}

    def resolve_permission(self, request_id, decision):
        self.decisions.append((request_id, decision))

    def stream_chat(self, body, path="/api/chat"):
        if self.ask:
            yield {"type": "permission_request", "request_id": "r1", "tool": body["name"], "summary": "Run it?"}
        if body["name"] == "slow":
            self.release.wait(10)
        for text in self.statuses:
            yield {"type": "status", "text": text}
        yield {"type": "tool_result", **self.results.get(body["name"], {"ok": True, "output": "done", "error_kind": ""})}


class Wire:
    def __init__(self, answer=None):
        self.lines: list = []
        self.answer = answer
        self.server = None
        self.asked: list[dict] = []

    def write(self, line: str) -> None:
        message = json.loads(line)
        self.lines.append(message)
        if isinstance(message, dict) and message.get("method") == "elicitation/create":
            self.asked.append(message)
            if self.answer is not None:
                reply = {"jsonrpc": "2.0", "id": message["id"], "result": self.answer}
                threading.Thread(target=self.server.handle_line, args=(json.dumps(reply),)).start()

    def result(self, request_id):
        return next(m for m in self.lines if isinstance(m, dict) and m.get("id") == request_id and "method" not in m)


def _server(engine, answer=None, timeout=5.0):
    wire = Wire(answer)
    server = mcp_serve.McpServer(lambda: engine, "/tmp", write=wire.write, err=io.StringIO(), permission_timeout=timeout)
    wire.server = server
    return server, wire


def _rpc(server, request_id, method, params=None):
    server.handle_line(json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}}))
    server.join()


def _initialized(engine, version, capabilities=None, answer=None, timeout=5.0):
    server, wire = _server(engine, answer, timeout)
    _rpc(server, 0, "initialize", {"protocolVersion": version, "capabilities": capabilities or {},
                                   "clientInfo": {"name": "t", "version": "1"}})
    assert wire.result(0)["result"]["protocolVersion"] == version
    return server, wire


@pytest.mark.parametrize("version, fields", [
    ("2024-11-05", {"name", "description", "inputSchema"}),
    ("2025-03-26", {"name", "description", "inputSchema", "annotations"}),
    ("2025-06-18", {"name", "title", "description", "inputSchema", "outputSchema", "annotations"}),
    ("2025-11-25", {"name", "title", "description", "inputSchema", "outputSchema", "annotations"}),
])
def test_descriptors_keep_only_the_fields_of_the_negotiated_version(version, fields):
    server, wire = _initialized(Engine(), version)
    _rpc(server, 1, "tools/list")
    (tool,) = wire.result(1)["result"]["tools"]
    assert set(tool) == fields
    assert wire.result(0)["result"]["capabilities"] == {"tools": {"listChanged": False}, "resources": {},
                                                    "prompts": {"listChanged": False}}


def test_versions_unknown_newer_and_the_stateless_revision():
    server, wire = _server(Engine())
    for request_id, requested in enumerate(("2026-07-28", "1900-01-01"), start=1):
        _rpc(server, request_id, "initialize", {"protocolVersion": requested, "capabilities": {}})
        assert wire.result(request_id)["result"]["protocolVersion"] == "2025-11-25"     # the latest we support
    _rpc(server, 3, "server/discover", {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}})
    assert wire.result(3)["error"]["code"] == -32601      # not a modern error: a dual-era client falls back


def test_tools_list_pages_with_an_opaque_cursor(monkeypatch):
    monkeypatch.setattr(mcp_serve, "PAGE_SIZE", 2)
    tools = [{**TOOL, "name": f"t{index}"} for index in range(5)]
    server, wire = _initialized(Engine(tools=tools), "2025-11-25")
    names, cursor, request_id = [], None, 1
    while True:
        _rpc(server, request_id, "tools/list", {"cursor": cursor} if cursor else {})
        page = wire.result(request_id)["result"]
        names += [tool["name"] for tool in page["tools"]]
        cursor, request_id = page.get("nextCursor"), request_id + 1
        if not cursor:
            break
    assert names == [f"t{index}" for index in range(5)] and request_id == 4
    _rpc(server, 9, "tools/list", {"cursor": "not-a-cursor"})
    assert wire.result(9)["error"]["code"] == -32602


INVALID = {"ok": False, "output": "ERROR: invalid arguments for weather: missing required argument `city`.",
           "error_kind": "invalid_input"}
UNKNOWN = {"ok": False, "output": "ERROR: Unknown tool: nope", "error_kind": "protocol"}
FAILED = {"ok": False, "output": "ERROR: disk full", "error_kind": "execution"}


@pytest.mark.parametrize("version", mcp_serve.SUPPORTED_VERSIONS)
def test_errors_are_mapped_as_each_version_says(version):
    server, wire = _initialized(Engine(results={"weather": INVALID, "nope": UNKNOWN, "fail": FAILED}), version)
    _rpc(server, 1, "tools/call", {"name": "nope", "arguments": {}})
    assert wire.result(1)["error"] == {"code": -32602, "message": "Unknown tool: nope"}
    _rpc(server, 2, "tools/call", {"name": "weather", "arguments": {}})
    if version == "2025-11-25":                            # input validation errors are tool execution errors
        assert wire.result(2)["result"]["isError"] is True and "`city`" in wire.result(2)["result"]["content"][0]["text"]
    else:                                                  # "Invalid arguments": a protocol error
        assert wire.result(2)["error"]["code"] == -32602 and "`city`" in wire.result(2)["error"]["message"]
    _rpc(server, 3, "tools/call", {"name": "fail", "arguments": {}})
    assert wire.result(3)["result"] == {"content": [{"type": "text", "text": "ERROR: disk full"}], "isError": True}


@pytest.mark.parametrize("version", mcp_serve.SUPPORTED_VERSIONS)
def test_structured_content_from_2025_06_18_with_its_serialized_json(version):
    value = {"temperature": 22.5, "conditions": "cloudy"}
    engine = Engine(results={"weather": {"ok": True, "output": "22.5, cloudy", "error_kind": "", "structured": value}})
    server, wire = _initialized(engine, version)
    _rpc(server, 1, "tools/call", {"name": "weather", "arguments": {}})
    result = wire.result(1)["result"]
    if version >= "2025-06-18":
        assert result["structuredContent"] == value
        assert [item["text"] for item in result["content"]] == ["22.5, cloudy", json.dumps(value)]
    else:
        assert "structuredContent" not in result and result["content"] == [{"type": "text", "text": "22.5, cloudy"}]


def test_elicitation_only_where_the_version_and_the_client_allow_it():
    accept = {"action": "accept", "content": {"decision": "allow_once"}}
    for version, capabilities, asked in (("2025-03-26", {"elicitation": {}}, False),      # no elicitation in 2025-03-26
                                         ("2025-06-18", {"elicitation": {}}, True),
                                         ("2025-11-25", {"elicitation": {}}, True),        # {} = form mode
                                         ("2025-11-25", {"elicitation": {"url": {}}}, False),
                                         ("2025-11-25", {}, False)):
        engine = Engine(ask=True)
        server, wire = _initialized(engine, version, capabilities, answer=accept)
        _rpc(server, 1, "tools/call", {"name": "weather", "arguments": {}})
        assert bool(wire.asked) is asked, (version, capabilities)
        assert engine.decisions == [("r1", "allow_once" if asked else "deny")]
    schema = wire_schema("2025-11-25")
    assert schema["oneOf"] == [{"const": "allow_once", "title": "Allow once"},
                               {"const": "allow_always", "title": "Always allow in this session"},
                               {"const": "deny", "title": "Deny"}] and "enumNames" not in schema
    assert wire_schema("2025-06-18")["enumNames"] == ["Allow once", "Always allow in this session", "Deny"]


def wire_schema(version):
    engine = Engine(ask=True)
    server, wire = _initialized(engine, version, {"elicitation": {}}, answer={"action": "decline"})
    _rpc(server, 1, "tools/call", {"name": "weather", "arguments": {}})
    return wire.asked[0]["params"]["requestedSchema"]["properties"]["decision"]


def test_a_batch_is_answered_only_with_2025_03_26():
    batch = [{"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"jsonrpc": "2.0", "method": "notifications/initialized"},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, 7]
    server, wire = _initialized(Engine(), "2025-03-26")
    server.handle_line(json.dumps(batch))
    server.join()
    (answers,) = [line for line in wire.lines if isinstance(line, list)]
    by_id = {answer["id"]: answer for answer in answers}
    assert set(by_id) == {1, 2, None} and by_id[1]["result"] == {} and by_id[2]["result"]["tools"]
    assert by_id[None]["error"]["code"] == -32600 and all(answer["jsonrpc"] == "2.0" for answer in answers)
    server.handle_line(json.dumps([]))
    assert wire.lines[-1]["error"]["code"] == -32600
    later, wire = _initialized(Engine(), "2025-06-18")
    later.handle_line(json.dumps(batch[:1]))
    later.join()
    assert wire.lines[-1] == {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}


def test_cancelled_call_stops_in_the_engine_and_gets_no_response():
    engine = Engine()
    server, wire = _initialized(engine, "2025-11-25")
    server.handle_line(json.dumps({"jsonrpc": "2.0", "id": "c-1", "method": "tools/call",
                                   "params": {"name": "slow", "arguments": {}}}))
    for _ in range(200):
        if server._calls:
            break
        threading.Event().wait(0.01)
    server.handle_line(json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled",
                                   "params": {"requestId": "c-1", "reason": "user"}}))
    server.join()
    assert engine.cancels and engine.cancels[0]["conversation_id"] == "c1"
    assert not any(isinstance(m, dict) and m.get("id") == "c-1" for m in wire.lines)
    server.handle_line(json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled",
                                   "params": {"requestId": "unknown"}}))                 # ignored
    _rpc(server, 5, "ping")
    assert wire.result(5)["result"] == {} and not server._calls


def test_cancelling_withdraws_the_open_permission_question():
    engine = Engine(ask=True)
    server, wire = _initialized(engine, "2025-11-25", {"elicitation": {}}, answer=None, timeout=10)
    server.handle_line(json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                   "params": {"name": "weather", "arguments": {}}}))
    for _ in range(300):
        if wire.asked:
            break
        threading.Event().wait(0.01)
    server.handle_line(json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 7}}))
    server.join()
    assert engine.decisions == [("r1", "deny")]
    withdrawn = [m for m in wire.lines if isinstance(m, dict) and m.get("method") == "notifications/cancelled"]
    assert withdrawn and withdrawn[0]["params"]["requestId"] == wire.asked[0]["id"]
    assert not any(isinstance(m, dict) and m.get("id") == 7 and "method" not in m for m in wire.lines)


@pytest.mark.parametrize("version", ["2024-11-05", "2025-11-25"])
def test_status_lines_become_progress_only_for_a_request_that_asks_for_it(version):
    engine = Engine(statuses=("Reading the page", "", "Summarising"))
    server, wire = _initialized(engine, version)
    _rpc(server, 1, "tools/call", {"name": "weather", "arguments": {}, "_meta": {"progressToken": "t-1"}})
    sent = [m["params"] for m in wire.lines if isinstance(m, dict) and m.get("method") == "notifications/progress"]
    if version >= "2025-03-26":
        assert sent == [{"progressToken": "t-1", "progress": 1, "message": "Reading the page"},
                        {"progressToken": "t-1", "progress": 2, "message": "Summarising"}]
    else:                                                      # no message field before 2025-03-26
        assert sent == [{"progressToken": "t-1", "progress": 1}, {"progressToken": "t-1", "progress": 2}]
    assert wire.result(1)["result"]["isError"] is False
    before = len(wire.lines)
    _rpc(server, 2, "tools/call", {"name": "weather", "arguments": {}})                   # no token: nothing sent
    assert not any(m.get("method") == "notifications/progress" for m in wire.lines[before:] if isinstance(m, dict))
    _rpc(server, 3, "tools/call", {"name": "weather", "arguments": {}, "_meta": {"progressToken": True}})
    assert not any(m.get("method") == "notifications/progress" for m in wire.lines[before:] if isinstance(m, dict))


@pytest.mark.parametrize("version", ["2024-11-05", "2025-11-25"])
def test_prompts_are_listed_and_got_and_a_bad_request_is_invalid_params(version):
    server, wire = _initialized(Engine(), version)
    assert wire.result(0)["result"]["capabilities"]["prompts"] == {"listChanged": False}
    _rpc(server, 1, "prompts/list")
    assert wire.result(1)["result"] == {"prompts": [PROMPT]}
    _rpc(server, 2, "prompts/get", {"name": "prompt-review", "arguments": {"file": "a.py"}})
    assert wire.result(2)["result"] == {"description": "A review", "messages": [
        {"role": "user", "content": {"type": "text", "text": "Review a.py."}}]}
    for request_id, params in ((3, {"name": "prompt-review", "arguments": {}}), (4, {"name": "ghost"}),
                               (5, {"arguments": {}}), (6, {"name": "prompt-review", "arguments": "x"})):
        _rpc(server, request_id, "prompts/get", params)
        assert wire.result(request_id)["error"]["code"] == -32602, params
