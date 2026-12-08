"""
`carlegid mcp-serve --http` (integrations/cli/carlegid_cli/mcp_http.py, mcp_http_session.py): the Streamable HTTP
transport of the same McpServer, in-process on a free port with the engine double of tests/support/mcp_serve_double.py.

The official SDK client (skipped when `mcp` is not installed) works through it at 2025-11-25 (a permission asked with
elicitation on the call's own event stream) and at 2026-07-28 (stateless, no session). With plain HTTP requests: every
request needs an accepted API key (401 with WWW-Authenticate otherwise), a foreign Host or Origin is refused (DNS
rebinding), an allowed origin gets CORS, sessions are per key and limited, a read_only key's session asks the engine for
read-only tools only, and the CLI refuses to start while integrations.mcp_serve.http is off or on a network address.
"""

from __future__ import annotations

import io
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT_ROOT / "integrations" / "cli"), str(PROJECT_ROOT / "tests" / "support")]

import mcp_serve_double  # noqa: E402
from carlegid_cli import mcp_http  # noqa: E402
from carlegid_cli.mcp_http_session import ScopedClient  # noqa: E402

KEYS = {"gk_full": mcp_http.KeyInfo("k-full", False), "gk_read": mcp_http.KeyInfo("k-read", True)}
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}


class Recording(mcp_serve_double.EngineDouble):
    """The double, remembering the paths and call bodies the CLI sent."""

    def __init__(self):
        super().__init__()
        self.paths: list[str] = []
        self.bodies: list[dict] = []
        self.late = 0.0                     # seconds before a call's first event (its stream is already waiting)

    def get(self, path):
        self.paths.append(path)
        return super().get(path)

    def stream_chat(self, body, path="/api/chat"):
        self.bodies.append(body)
        if self.late:
            time.sleep(self.late)
        yield from super().stream_chat(body, path)


def _check(key: str) -> mcp_http.KeyInfo:
    if key in KEYS:
        return KEYS[key]
    raise mcp_http.HttpError(401, "Invalid API key")


@pytest.fixture
def served():
    engine = Recording()
    transport = mcp_http.Transport(lambda: engine, str(PROJECT_ROOT), _check, port=0, origins=["http://localhost:5173"],
                                   max_sessions=2, err=io.StringIO(), permission_timeout=10)
    server = mcp_http.make_server(transport, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield transport, f"http://127.0.0.1:{server.server_address[1]}/mcp", engine
    server.shutdown()
    server.server_close()
    transport.close_all()


def _send(url, body=None, method="POST", key="gk_full", **headers):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", headers.pop("content_type", "application/json"))
    if key:
        request.add_header("Authorization", f"Bearer {key}")
    for name, value in headers.items():
        request.add_header(name.replace("_", "-"), value)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers), response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read().decode()


def _session(url, key="gk_full"):
    status, headers, body = _send(url, INIT, key=key)
    assert status == 200, body
    return headers["Mcp-Session-Id"], json.loads(body)


# --------------------------------------------------------------------------- the official SDK client

def _sdk_http_client(httpx):
    """
    The client the SDK itself would make (mcp.shared._httpx_utils: 30 s, 300 s to read an SSE stream) with the key, not
    httpx's 5 s default: with it, a stream silent for 5 s ended as "SSE stream ended without a response".
    """
    return httpx.AsyncClient(headers={"Authorization": "Bearer gk_full"}, timeout=httpx.Timeout(30.0, read=300.0))


def test_the_sdk_client_over_http_with_a_permission_asked_on_the_stream(served):
    anyio = pytest.importorskip("anyio")
    httpx = pytest.importorskip("httpx")
    types = pytest.importorskip("mcp.types")
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared.exceptions import MCPError

    transport, url, _ = served

    async def elicit(context, params):
        return types.ElicitResult(action="accept", content={"decision": "allow_once"})

    async def scenario():
        async with _sdk_http_client(httpx) as client:
            async with streamable_http_client(url, http_client=client) as streams:
                async with ClientSession(streams[0], streams[1], elicitation_callback=elicit) as session:
                    assert (await session.initialize()).protocol_version == "2025-11-25"
                    assert len(transport.sessions) == 1
                    names = {tool.name for tool in (await session.list_tools()).tools}
                    assert names == {"echo", "weather", "broken", "guarded", "slow"}
                    assert (await session.call_tool("echo", {"text": "hi"})).content[0].text == "hi"
                    guarded = await session.call_tool("guarded", {"text": "ok"})      # elicitation over SSE
                    assert not guarded.is_error and guarded.content[0].text == "ok", (guarded.content,
                                                                                      transport.err.getvalue())
                    weather = await session.call_tool("weather", {})
                    assert weather.structured_content == {"temperature": 22.5, "conditions": "cloudy"}
                    with pytest.raises(MCPError):
                        await session.call_tool("nope", {})
        assert transport.sessions == {}                                  # the SDK's DELETE closed it

    anyio.run(scenario)


def test_the_sdk_client_at_the_stateless_revision_needs_no_session(served):
    anyio = pytest.importorskip("anyio")
    httpx = pytest.importorskip("httpx")
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    transport, url, _ = served

    async def scenario():
        async with _sdk_http_client(httpx) as client:
            async with Client(streamable_http_client(url, http_client=client)) as mcp_client:
                assert mcp_client.session.protocol_version == "2026-07-28"
                done = await mcp_client.call_tool("echo", {"text": "stateless"})
                assert done.content[0].text == "stateless" and done.result_type == "complete"
        assert transport.sessions == {} and set(transport.stateless) == {"k-full"}

    anyio.run(scenario)


# --------------------------------------------------------------------------- the checks of every request

def test_a_key_is_required_and_checked(served):
    _, url, _ = served
    status, headers, _ = _send(url, INIT, key="")
    assert status == 401 and headers["WWW-Authenticate"].startswith("Bearer")
    status, headers, _ = _send(url, INIT, key="gk_wrong")
    assert status == 401 and "invalid_token" in headers["WWW-Authenticate"]
    assert _send(url, INIT)[0] == 200


def test_dns_rebinding_a_foreign_host_or_origin_is_refused(served):
    _, url, _ = served
    assert _send(url, INIT, Host="evil.example:80")[0] == 403
    assert _send(url, INIT, Origin="http://evil.example")[0] == 403
    assert _send(url, INIT, Origin="null")[0] == 403
    status, headers, _ = _send(url, INIT, Origin="http://localhost:5173")
    assert status == 200 and headers["Access-Control-Allow-Origin"] == "http://localhost:5173"
    assert "Mcp-Session-Id" in headers["Access-Control-Expose-Headers"]
    assert _send(url, None, method="OPTIONS", key="", Origin="http://localhost:5173")[0] == 204
    assert _send(url, None, method="OPTIONS", key="", Origin="http://evil.example")[0] == 403


def test_the_request_rules(served):
    _, url, _ = served
    assert _send(url, INIT, content_type="text/plain")[0] == 415         # no simple cross-site POST
    assert _send(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})[0] == 400        # no session
    assert _send(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, Mcp_Session_Id="nope")[0] == 404
    assert _send(url, INIT, MCP_Protocol_Version="1999-01-01")[0] == 400
    assert _send(url, None, method="GET")[0] == 405
    assert _send(url.replace("/mcp", "/other"), INIT)[0] == 404
    import http.client
    from urllib.parse import urlsplit

    connection = http.client.HTTPConnection(urlsplit(url).netloc, timeout=10)       # refused before the body is read
    connection.putrequest("POST", "/mcp")
    for name, value in (("Content-Type", "application/json"), ("Authorization", "Bearer gk_full"),
                        ("Content-Length", str(mcp_http.MAX_BODY_BYTES + 1))):
        connection.putheader(name, value)
    connection.endheaders()
    assert connection.getresponse().status == 413
    connection.close()


def test_a_session_belongs_to_its_key_and_ends_with_delete(served):
    transport, url, _ = served
    session_id, result = _session(url)
    assert result["result"]["protocolVersion"] == "2025-11-25"
    assert _send(url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, Mcp_Session_Id=session_id)[0] == 202
    status, _, body = _send(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, Mcp_Session_Id=session_id)
    assert status == 200 and len(json.loads(body)["result"]["tools"]) == 5
    assert _send(url, {"jsonrpc": "2.0", "id": 3, "method": "ping"}, key="gk_read", Mcp_Session_Id=session_id)[0] == 404
    assert _send(url, None, method="DELETE", Mcp_Session_Id=session_id)[0] == 204
    assert transport.sessions == {}
    assert _send(url, {"jsonrpc": "2.0", "id": 4, "method": "ping"}, Mcp_Session_Id=session_id)[0] == 404


def test_sessions_are_limited(served):
    _, url, _ = served
    _session(url)
    _session(url)
    assert _send(url, INIT)[0] == 503                                     # max_sessions = 2


def test_a_tools_call_streams_and_a_batch_needs_its_revision(served):
    _, url, _ = served
    session_id, _ = _session(url)
    status, headers, body = _send(url, {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                                        "params": {"name": "echo", "arguments": {"text": "streamed"}}},
                                  Mcp_Session_Id=session_id, Accept="application/json, text/event-stream")
    assert status == 200 and headers["Content-Type"] == "text/event-stream"
    events = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]
    assert events[-1]["id"] == 5 and events[-1]["result"]["content"][0]["text"] == "streamed"
    batch = [{"jsonrpc": "2.0", "id": 6, "method": "ping"}, {"jsonrpc": "2.0", "id": 7, "method": "ping"}]
    assert _send(url, batch, Mcp_Session_Id=session_id)[0] == 400         # batches only at 2025-03-26


def test_a_permission_asked_after_the_stream_started_reaches_the_client_at_once(served, monkeypatch):
    """
    Regression (a load-flaky SDK test, 2026-12-08): a POST's stream woke only at the end of the POST or every
    KEEPALIVE_S (15 s), never for a new message: a permission question that came after the stream's first look (a
    loaded machine) reached the client 15 s later, past the 10 s permission timeout (denied). KEEPALIVE_S far away here.
    """
    transport, url, engine = served
    monkeypatch.setattr(mcp_http, "KEEPALIVE_S", 120.0)
    init = {**INIT, "params": {**INIT["params"], "capabilities": {"elicitation": {}}}}
    status, headers, body = _send(url, init)
    assert status == 200, body
    session = headers["Mcp-Session-Id"]
    engine.late = 0.5                                         # the question comes after the stream's first look
    call = {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
            "params": {"name": "guarded", "arguments": {"text": "late"}}}
    request = urllib.request.Request(url, data=json.dumps(call).encode(), method="POST", headers={
        "Content-Type": "application/json", "Authorization": "Bearer gk_full", "Mcp-Session-Id": session,
        "Accept": "application/json, text/event-stream"})
    messages = []
    with urllib.request.urlopen(request, timeout=60) as stream:       # the old wake-up: 120 s, a timeout here
        for line in stream:
            if not line.startswith(b"data: "):
                continue
            messages.append(json.loads(line[6:]))
            if messages[-1].get("method") == "elicitation/create":
                answer = {"jsonrpc": "2.0", "id": messages[-1]["id"],
                          "result": {"action": "accept", "content": {"decision": "allow_once"}}}
                assert _send(url, answer, Mcp_Session_Id=session)[0] == 202
            elif messages[-1].get("id") == 9:
                break
    assert [m.get("method") for m in messages] == ["elicitation/create", None]
    assert messages[-1]["result"]["content"][0]["text"] == "late", transport.err.getvalue()


def test_a_read_only_key_gets_only_read_only_tools_from_the_engine(served):
    _, url, engine = served
    session_id, _ = _session(url, key="gk_read")
    _send(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, key="gk_read", Mcp_Session_Id=session_id)
    _send(url, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "echo", "arguments": {"text": "a"}}},
          key="gk_read", Mcp_Session_Id=session_id)
    assert "/api/mcp-serve/tools?read_only=true" in engine.paths
    assert engine.bodies and all(body["read_only"] is True for body in engine.bodies)


def test_the_scoped_client_rewrites_only_the_mcp_routes():
    engine = Recording()
    scoped = ScopedClient(engine)
    scoped.get("/api/other")
    list(scoped.stream_chat({"name": "echo", "arguments": {"text": "x"}, "conversation_id": "c1"},
                            path="/api/mcp-serve/call"))
    assert engine.paths == ["/api/other"] and engine.bodies[0]["read_only"] is True
    assert scoped.list_projects() == []                                   # everything else is the engine client's


# --------------------------------------------------------------------------- starting it

class StartEngine:
    def __init__(self, http):
        self.http = http

    def get(self, path):
        return {"tools": [], "http": self.http}


@pytest.mark.parametrize("options, listen, expected", [
    ({"enabled": False}, "", "the HTTP transport is off"),
    ({"enabled": True, "allow_network": False}, "192.168.1.20:8789", "is not a loopback address"),
    ({"enabled": True}, "127.0.0.1:port", "not a port"),
])
def test_it_does_not_start_while_off_or_on_a_network_address(monkeypatch, options, listen, expected):
    monkeypatch.setattr(mcp_http, "EngineClient", lambda url, token=None: StartEngine(options))
    err = io.StringIO()
    assert mcp_http.run_http("http://127.0.0.1:8780", "t", str(PROJECT_ROOT), listen, err=err) == 2
    assert expected in err.getvalue()


def test_the_key_check_asks_the_engine():
    from carlegid_cli.client import EngineError

    class Engine:
        def __init__(self, answer):
            self.answer = answer

        def post(self, path, body):
            assert path == "/api/mcp-serve/key" and body == {"key": "gk_x"}
            if isinstance(self.answer, EngineError):
                raise self.answer
            return self.answer

    assert mcp_http.engine_key_check(Engine({"key_id": "k", "read_only": True}))("gk_x") == mcp_http.KeyInfo("k", True)
    for status, expected in ((403, 403), (401, 401), (0, 502)):
        with pytest.raises(mcp_http.HttpError) as caught:
            mcp_http.engine_key_check(Engine(EngineError(status, "no")))("gk_x")
        assert caught.value.status == expected
