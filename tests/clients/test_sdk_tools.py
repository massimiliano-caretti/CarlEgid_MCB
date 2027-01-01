"""
The custom tools of carlegid_sdk (integrations/python-client/carlegid_sdk/tools.py): the script's MCP server.
  - the JSON-RPC side: initialize, ping, tools/list, tools/call (plain and coroutine handlers, an exception as an
    error result), server/discover and unknown methods "method not found", notifications, batches;
  - the HTTP side: loopback only, the bearer token required;
  - the round trip with a fake engine over real HTTP: query() sends the server in the chat request, the engine
    lists and calls the tool through that address, the call's result comes back as a ToolResult, the permission
    for the tool is answered by can_use_tool.
"""

from __future__ import annotations

import asyncio
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import tests.support.in_memory_engine  # noqa: F401  (puts integrations/python-client on sys.path)
from carlegid_sdk import CarlEgidOptions, ToolResult, create_mcp_server, query, tool
from carlegid_sdk.tools import METHOD_NOT_FOUND, schema_of


@tool("add", "Add two numbers", {"a": float, "b": float})
def add(args):
    return str(args["a"] + args["b"])


@tool("weather", "The weather of a city", {"type": "object", "properties": {"city": {"type": "string"}}})
async def weather(args):
    await asyncio.sleep(0)
    return {"city": args.get("city"), "sky": "clear"}


@tool("broken", "Always fails")
def broken(args):
    raise ValueError("no such thing")


def rpc(server, method, params=None, ident=1):
    return server.handle({"jsonrpc": "2.0", "id": ident, "method": method, "params": params or {}})


def post(url, message, token):
    request = urllib.request.Request(url, data=json.dumps(message).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **(
                                         {"Authorization": f"Bearer {token}"} if token else {})})
    with urllib.request.urlopen(request, timeout=5) as response:
        raw = response.read()
        return response.status, (json.loads(raw) if raw else None)


# --------------------------------------------------------------------------- #
# JSON-RPC
# --------------------------------------------------------------------------- #

def test_schemas_from_python_types_or_as_given():
    assert schema_of({"a": float, "n": int}) == {"type": "object", "properties": {"a": {"type": "number"},
                                                 "n": {"type": "integer"}}, "required": ["a", "n"]}
    given = {"type": "object", "properties": {"x": {"type": "string"}}}
    assert schema_of(given) == given and schema_of(None) == {"type": "object", "properties": {}}


def test_the_server_answers_the_protocol():
    server = create_mcp_server("calc", [add, weather, broken])
    init = rpc(server, "initialize", {"protocolVersion": "2025-06-18"})["result"]
    assert init["protocolVersion"] == "2025-06-18" and init["serverInfo"]["name"] == "calc"
    assert rpc(server, "initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"] == "2025-06-18"
    assert rpc(server, "ping")["result"] == {}
    listed = rpc(server, "tools/list")["result"]["tools"]
    assert [t["name"] for t in listed] == ["add", "weather", "broken"] and listed[0]["inputSchema"]["required"] == ["a", "b"]
    assert rpc(server, "tools/call", {"name": "add", "arguments": {"a": 2, "b": 3}})["result"]["content"] == \
        [{"type": "text", "text": "5"}]
    sky = rpc(server, "tools/call", {"name": "weather", "arguments": {"city": "Rome"}})["result"]
    assert json.loads(sky["content"][0]["text"]) == {"city": "Rome", "sky": "clear"} and not sky["isError"]
    failed = rpc(server, "tools/call", {"name": "broken"})["result"]
    assert failed["isError"] and "no such thing" in failed["content"][0]["text"]
    assert "error" in rpc(server, "tools/call", {"name": "missing"})
    assert rpc(server, "server/discover")["error"]["code"] == METHOD_NOT_FOUND     # the bridge falls back to initialize
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    batch = server.handle([{"jsonrpc": "2.0", "id": 1, "method": "ping"},
                           {"jsonrpc": "2.0", "method": "notifications/initialized"}])
    assert batch == [{"jsonrpc": "2.0", "id": 1, "result": {}}]
    assert server.calls == [("add", {"a": 2, "b": 3}), ("weather", {"city": "Rome"}), ("broken", {})]
    with pytest.raises(ValueError):
        create_mcp_server("twice", [add, add])


def test_the_http_server_is_loopback_and_needs_its_token():
    with create_mcp_server("calc", [add]) as server:
        assert server.url.startswith("http://127.0.0.1:")
        status, answer = post(server.url, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, server.token)
        assert status == 200 and answer["result"]["tools"][0]["name"] == "add"
        status, answer = post(server.url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, server.token)
        assert status == 202 and answer is None
        for token in ("", "wrong"):
            with pytest.raises(urllib.error.HTTPError) as refused:
                post(server.url, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token)
            assert refused.value.code == 401


# --------------------------------------------------------------------------- #
# Round trip with a fake engine (real HTTP on both sides)
# --------------------------------------------------------------------------- #

class FakeEngine(ThreadingHTTPServer):
    """POST /api/chat calls the request's MCP server as the bridge would, and streams what happened."""
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), EngineHandler)
        self.decisions: dict[str, str] = {}
        self.decided = threading.Event()
        self.bodies: list[dict] = []

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"


class EngineHandler(BaseHTTPRequestHandler):
    server: FakeEngine

    def log_message(self, *args):
        pass

    def _json(self, data, status=200):
        raw = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/api/version":
            return self._json({"version": "G:001.0027"})
        self._json({"detail": "nope"}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path.startswith("/api/permissions/"):
            self.server.decisions[self.path.rsplit("/", 1)[1]] = body["decision"]
            self.server.decided.set()
            return self._json({"ok": True})
        if self.path != "/api/chat":
            return self._json({"detail": "nope"}, 404)
        self.server.bodies.append(body)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def send(event):
            self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
            self.wfile.flush()

        def mcp(server, method, params=None):
            message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
            request = urllib.request.Request(server["url"], data=json.dumps(message).encode(), method="POST",
                                             headers={"Content-Type": "application/json", **server["headers"]})
            with urllib.request.urlopen(request, timeout=5) as response:
                return json.loads(response.read())["result"]

        send({"type": "conversation", "conversation": {"id": "c-tools"}})
        server = body["mcp_servers"]["calc"]
        remote = mcp(server, "tools/list")["tools"][0]["name"]
        name = f"mcp__calc__{remote}"
        send({"type": "tool_call", "call_id": "t1", "name": name, "arguments": {"a": 20, "b": 22}})
        send({"type": "permission_request", "request_id": "p1", "tool": name, "arguments": {"a": 20, "b": 22},
              "summary": "Use calc", "warning": "", "folder": ""})
        self.server.decided.wait(5)
        if self.server.decisions.get("p1") == "allow_once":
            result = mcp(server, "tools/call", {"name": remote, "arguments": {"a": 20, "b": 22}})
            send({"type": "tool_result", "call_id": "t1", "name": name, "ok": not result["isError"],
                  "output": result["content"][0]["text"]})
        send({"type": "message_end", "message": {"id": "m1", "content": "The sum is 42."}})
        send({"type": "done"})


@pytest.fixture()
def fake_engine():
    server = FakeEngine()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def test_custom_tool_round_trip_through_the_engine(fake_engine):
    calc = create_mcp_server("calc", [add])
    asked = []

    def decide(tool_name, arguments, context):
        asked.append(tool_name)
        return "allow" if tool_name == "mcp__calc__add" else "deny"

    options = CarlEgidOptions(base_url=fake_engine.url, token="t", mcp_servers={"calc": calc}, can_use_tool=decide)

    async def run():
        return [message async for message in query("20 + 22?", options)]
    messages = asyncio.run(run())
    results = [m for m in messages if isinstance(m, ToolResult)]
    assert results and results[0].output == "42" and results[0].ok
    assert calc.calls == [("add", {"a": 20, "b": 22})] and asked == ["mcp__calc__add"]
    assert fake_engine.decisions == {"p1": "allow_once"} and messages[-1].result == "The sum is 42."
    assert fake_engine.bodies[0]["mcp_servers"]["calc"]["headers"]["Authorization"] == f"Bearer {calc.token}"
