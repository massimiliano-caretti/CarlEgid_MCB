"""
`carlegid mcp-serve` at the stateless protocol revision 2026-07-28 (integrations/cli/carlegid_cli/mcp_modern.py), in
process with an engine double: server/discover, the per-request envelope (-32602 when incomplete, -32022 with the
supported versions), tools/list and tools/call with resultType and the cache hints, a permission dialog as a Multi
Round-Trip Request (input_required + an HMAC-protected requestState, retried with inputResponses), a refusal without
the elicitation capability, the expiry of an unanswered question, cancellation, the modern chat kept apart from the
handshake session's, and the setting off (exactly the handshake-only behaviour). The handshake revisions are in
test_clients_mcp_serve_protocol.py; the official SDK client at 2026-07-28 in test_clients_mcp_interop.py.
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

from carlegid_cli import mcp_modern, mcp_serve  # noqa: E402

TOOL = {"name": "weather", "title": "Weather", "description": "Weather.", "inputSchema": {"type": "object"},
        "outputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}}
MODERN = "2026-07-28"
INVALID = {"ok": False, "output": "ERROR: invalid arguments for weather: missing required argument `city`.",
           "error_kind": "invalid_input"}
UNKNOWN = {"ok": False, "output": "ERROR: Unknown tool: nope", "error_kind": "protocol"}


class Engine:
    """The engine as the CLI sees it. A call to `guarded` asks a permission and waits for the decision, like the engine."""

    def __init__(self, revision_2026=True, results=None):
        self.revision_2026 = revision_2026
        self.results = results or {}
        self.decisions: list[tuple[str, str]] = []
        self.decided = threading.Event()
        self.conversations: list[str] = []
        self.calls: list[dict] = []
        self.cancels: list[dict] = []
        self.release = threading.Event()
        self.gets = 0

    def get(self, path):
        self.gets += 1
        answer = {"tools": [TOOL, {**TOOL, "name": "guarded", "title": None}]}
        if self.revision_2026 is not None:
            answer["revision_2026"] = self.revision_2026
        return answer

    def list_projects(self):
        return []

    def create_conversation(self, model=None, project_id=None):
        self.conversations.append(f"c{len(self.conversations) + 1}")
        return {"id": self.conversations[-1]}

    def set_code_folder(self, conversation_id, folder):
        return {}

    def patch(self, path, body):
        return {}

    def post(self, path, body):
        self.cancels.append(body)
        self.release.set()
        return {"cancelled": True}

    def resolve_permission(self, request_id, decision):
        self.decisions.append((request_id, decision))
        self.decided.set()

    def stream_chat(self, body, path="/api/chat"):
        self.calls.append(body)
        name = body["name"]
        if name == "guarded":
            for number in (1, 2) if body["arguments"].get("twice") else (1,):
                self.decided.clear()
                yield {"type": "permission_request", "request_id": f"r{number}", "tool": name, "summary": "Run it?",
                       "destructive": {"items": []} if body["arguments"].get("destructive") else None}
                self.decided.wait(10)
            allowed = self.decisions and self.decisions[-1][1] in {"allow_once", "confirm_destructive"}
            yield {"type": "tool_result", "ok": bool(allowed), "output": "done" if allowed else "ERROR: denied",
                   "error_kind": ""}
            return
        if name == "slow":
            self.release.wait(10)
        yield {"type": "tool_result", **self.results.get(name, {"ok": True, "output": "done", "error_kind": ""})}


class Wire:
    def __init__(self):
        self.lines: list = []

    def write(self, line: str) -> None:
        self.lines.append(json.loads(line))

    def result(self, request_id):
        return next(m for m in self.lines if isinstance(m, dict) and m.get("id") == request_id and "method" not in m)


def _server(engine, timeout=5.0):
    wire = Wire()
    server = mcp_serve.McpServer(lambda: engine, "/tmp", write=wire.write, err=io.StringIO(), permission_timeout=timeout)
    return server, wire


def _meta(version=MODERN, capabilities=None):
    return {"io.modelcontextprotocol/protocolVersion": version,
            "io.modelcontextprotocol/clientCapabilities": capabilities if capabilities is not None else {},
            "io.modelcontextprotocol/clientInfo": {"name": "modern-test", "version": "1"}}


def _rpc(server, wire, request_id, method, params=None):
    server.handle_line(json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}}))
    server.join()
    return wire.result(request_id)


SERVER_INFO = {"io.modelcontextprotocol/serverInfo": {"name": "carlegid", "title": "CarlEgid",
                                                      "version": mcp_modern.__version__}}


def test_discover_answers_the_modern_era():
    server, wire = _server(Engine())
    result = _rpc(server, wire, 1, "server/discover", {"_meta": _meta()})["result"]
    capabilities = {"tools": {"listChanged": False}, "resources": {}, "prompts": {"listChanged": False},
                    "extensions": {"io.modelcontextprotocol/tasks": {}}}          # I213 M3 / M4
    assert result == {"supportedVersions": [MODERN], "capabilities": capabilities,
                      "instructions": mcp_serve.INSTRUCTIONS, "ttlMs": 0, "cacheScope": "private",
                      "resultType": "complete", "_meta": SERVER_INFO}


@pytest.mark.parametrize("revision_2026", [False, None])        # off, or an engine that does not say it
def test_with_the_setting_off_nothing_changes(revision_2026):
    server, wire = _server(Engine(revision_2026=revision_2026))
    assert _rpc(server, wire, 1, "server/discover", {"_meta": _meta()})["error"] == {
        "code": -32601, "message": "Method not found: server/discover"}
    listing = _rpc(server, wire, 2, "tools/list", {"_meta": _meta()})["result"]
    assert set(listing) == {"tools"}                                  # served by the handshake handler, as before
    assert _rpc(server, wire, 3, "ping", {"_meta": _meta()})["result"] == {}


def test_the_envelope_is_checked_on_every_request():
    server, wire = _server(Engine())
    assert _rpc(server, wire, 1, "server/discover")["error"]["code"] == -32602           # no _meta
    missing = _rpc(server, wire, 2, "tools/list", {"_meta": {"io.modelcontextprotocol/protocolVersion": MODERN}})
    assert missing["error"]["code"] == -32602 and "clientCapabilities" in missing["error"]["message"]
    old = _rpc(server, wire, 3, "tools/list", {"_meta": _meta("2025-11-25")})["error"]
    assert old == {"code": -32022, "message": "Unsupported protocol version",
                   "data": {"supported": [MODERN, *mcp_serve.SUPPORTED_VERSIONS], "requested": "2025-11-25"}}
    assert _rpc(server, wire, 4, "server/discover", {"_meta": _meta("2099-01-01")})["error"]["code"] == -32022
    assert _rpc(server, wire, 5, "ping", {"_meta": _meta()})["error"]["code"] == -32601   # not a 2026-07-28 request
    assert _rpc(server, wire, 6, "subscriptions/listen", {"_meta": _meta()})["error"]["code"] == -32601


def test_tools_list_and_call_have_the_new_result_shape(monkeypatch):
    monkeypatch.setattr(mcp_serve, "PAGE_SIZE", 1)
    value = {"temperature": 22.5}
    engine = Engine(results={"weather": {"ok": True, "output": "22.5", "error_kind": "", "structured": value},
                             "bad": INVALID, "nope": UNKNOWN})
    server, wire = _server(engine)
    page = _rpc(server, wire, 1, "tools/list", {"_meta": _meta()})["result"]
    assert set(page["tools"][0]) == {"name", "title", "description", "inputSchema", "outputSchema", "annotations"}
    assert page["resultType"] == "complete" and page["ttlMs"] == 0 and page["cacheScope"] == "private"
    following = _rpc(server, wire, 2, "tools/list", {"_meta": _meta(), "cursor": page["nextCursor"]})["result"]
    assert [tool["name"] for tool in following["tools"]] == ["guarded"] and "nextCursor" not in following
    done = _rpc(server, wire, 3, "tools/call", {"_meta": _meta(), "name": "weather", "arguments": {}})["result"]
    assert done == {"content": [{"type": "text", "text": "22.5"}, {"type": "text", "text": json.dumps(value)}],
                    "isError": False, "structuredContent": value, "resultType": "complete", "_meta": SERVER_INFO}
    invalid = _rpc(server, wire, 4, "tools/call", {"_meta": _meta(), "name": "bad", "arguments": {}})["result"]
    assert invalid["isError"] is True and "`city`" in invalid["content"][0]["text"]       # a tool execution error
    assert _rpc(server, wire, 5, "tools/call", {"_meta": _meta(), "name": "nope"})["error"]["code"] == -32602
    assert server.protocol_version == "2025-11-25" and not server.initialized             # no session state touched


def _asked(server, wire, request_id, arguments=None, capabilities=None):
    params = {"_meta": _meta(capabilities=capabilities if capabilities is not None else {"elicitation": {}}),
              "name": "guarded", "arguments": arguments or {}}
    return _rpc(server, wire, request_id, "tools/call", params)


def _retry(server, wire, request_id, asked, answer, arguments=None):
    params = {"_meta": _meta(capabilities={"elicitation": {}}), "name": "guarded", "arguments": arguments or {},
              "requestState": asked["result"]["requestState"]}
    if answer is not None:
        params["inputResponses"] = {"permission": answer}
    return _rpc(server, wire, request_id, "tools/call", params)


ALLOW = {"action": "accept", "content": {"decision": "allow_once"}}


def test_a_permission_is_a_multi_round_trip_request():
    engine = Engine()
    server, wire = _server(engine)
    asked = _asked(server, wire, 1)
    result = asked["result"]
    assert result["resultType"] == "input_required" and set(result) == {"resultType", "inputRequests",
                                                                       "requestState", "_meta"}
    request = result["inputRequests"]["permission"]
    assert request["method"] == "elicitation/create" and request["params"]["mode"] == "form"
    assert request["params"]["message"] == "Run it?"
    decision = request["params"]["requestedSchema"]["properties"]["decision"]
    assert decision["oneOf"] == [{"const": "allow_once", "title": "Allow once"}, {"const": "deny", "title": "Deny"}]
    assert engine.decisions == []                                     # the call waits in the engine
    again = _retry(server, wire, 2, asked, None)                       # the answer is missing: asked again
    assert again["result"]["resultType"] == "input_required" and engine.decisions == []
    done = _retry(server, wire, 3, again, ALLOW)["result"]
    assert done["resultType"] == "complete" and done["isError"] is False and engine.decisions == [("r1", "allow_once")]
    assert len(engine.calls) == 1                                     # one call in the engine across the round trips


def test_two_dialogs_and_a_destructive_one():
    engine = Engine()
    server, wire = _server(engine)
    arguments = {"twice": True, "destructive": True}
    first = _asked(server, wire, 1, arguments)
    decision = first["result"]["inputRequests"]["permission"]["params"]["requestedSchema"]["properties"]["decision"]
    assert [choice["const"] for choice in decision["oneOf"]] == ["confirm_destructive", "deny"]
    confirm = {"action": "accept", "content": {"decision": "confirm_destructive"}}
    second = _retry(server, wire, 2, first, confirm, arguments)
    assert second["result"]["resultType"] == "input_required"
    done = _retry(server, wire, 3, second, confirm, arguments)["result"]
    assert done["isError"] is False and engine.decisions == [("r1", "confirm_destructive"), ("r2", "confirm_destructive")]


@pytest.mark.parametrize("answer", [{"action": "decline"}, {"action": "cancel"},
                                    {"action": "accept", "content": {"decision": "allow_always"}}])
def test_anything_but_an_offered_choice_is_a_refusal(answer):
    engine = Engine()
    server, wire = _server(engine)
    done = _retry(server, wire, 2, _asked(server, wire, 1), answer)["result"]
    assert done["isError"] is True and engine.decisions == [("r1", "deny")]


def test_the_request_state_is_verified():
    engine = Engine()
    server, wire = _server(engine)
    asked = _asked(server, wire, 1)
    state = asked["result"]["requestState"]
    payload, _, mac = state.partition(".")
    forged = {**asked, "result": {**asked["result"], "requestState": f"{payload}.{mac[:-4]}AAAA"}}
    assert _retry(server, wire, 2, forged, ALLOW)["error"]["code"] == -32602
    other = _retry(server, wire, 3, asked, ALLOW, {"other": 1})["error"]
    assert other["code"] == -32602 and "another tool call" in other["message"]
    assert engine.decisions == []                                     # nothing was resolved by a bad state
    assert _retry(server, wire, 4, asked, ALLOW)["result"]["isError"] is False
    replay = _retry(server, wire, 5, asked, ALLOW)["error"]           # used once: the call is no longer waiting
    assert replay["code"] == -32602 and len(engine.calls) == 1
    signer = mcp_modern.StateSigner()
    with pytest.raises(mcp_modern.RpcError, match="expired"):
        signer.verify(signer.sign("h", "guarded", {}, -1), "guarded", {})


def test_without_elicitation_the_question_is_denied():
    for capabilities in ({}, {"elicitation": {"url": {}}}):
        engine = Engine()
        server, wire = _server(engine)
        done = _asked(server, wire, 1, capabilities=capabilities)["result"]
        assert done["resultType"] == "complete" and done["isError"] is True and engine.decisions == [("r1", "deny")]


def test_an_unanswered_question_expires_as_a_refusal_and_so_does_closing_stdin():
    engine = Engine()
    server, wire = _server(engine, timeout=0.2)
    asked = _asked(server, wire, 1)
    assert engine.decided.wait(5) and engine.decisions == [("r1", "deny")]
    assert _retry(server, wire, 2, asked, ALLOW)["error"]["code"] == -32602        # expired
    engine = Engine()
    server, wire = _server(engine)
    asked = _asked(server, wire, 1)
    assert asked["result"]["resultType"] == "input_required"
    server.serve(io.StringIO(""))                                     # the client closed stdin
    assert engine.decided.wait(5) and engine.decisions == [("r1", "deny")]


def test_a_modern_call_can_be_cancelled():
    engine = Engine()
    server, wire = _server(engine)
    server.handle_line(json.dumps({"jsonrpc": "2.0", "id": "m-1", "method": "tools/call",
                                   "params": {"_meta": _meta(), "name": "slow", "arguments": {}}}))
    for _ in range(300):
        if server._calls:
            break
        threading.Event().wait(0.01)
    server.handle_line(json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled",
                                   "params": {"requestId": "m-1"}}))
    server.join()
    assert engine.cancels and engine.cancels[0]["conversation_id"] == "c1"
    assert not any(isinstance(m, dict) and m.get("id") == "m-1" for m in wire.lines)


def test_the_two_eras_share_the_process_but_not_the_chat():
    engine = Engine()
    server, wire = _server(engine)
    assert _rpc(server, wire, 1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})[
        "result"]["protocolVersion"] == "2025-06-18"
    _rpc(server, wire, 2, "tools/call", {"name": "weather", "arguments": {}})
    _rpc(server, wire, 3, "tools/call", {"_meta": _meta(), "name": "weather", "arguments": {}})
    _rpc(server, wire, 4, "tools/call", {"_meta": _meta(), "name": "weather", "arguments": {}})
    assert [call["conversation_id"] for call in engine.calls] == ["c1", "c2", "c2"]
    assert server.protocol_version == "2025-06-18"                     # the session's version is untouched
    legacy = _rpc(server, wire, 5, "tools/call", {"name": "weather", "arguments": {}})["result"]
    assert "resultType" not in legacy and "_meta" not in legacy
    assert engine.gets == 1                                           # the setting is read once
