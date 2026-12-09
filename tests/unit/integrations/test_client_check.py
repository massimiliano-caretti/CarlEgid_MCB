"""
STR-3: the real connection check of a coding client (engine/integrations/client_check.py, POST
/api/system/client-configs/check). First against FakeV1, a scripted /v1 server (httpx.MockTransport) that answers each
protocol as a server would, well or badly; then through CarlEgid's own /v1 routes (in process, a scripted Ollama), so
the requests the check sends are ones the engine accepts. No model runs and nothing leaves the process.
"""

from __future__ import annotations

import asyncio
import http.server
import json
import threading
from types import SimpleNamespace

import httpx
import pytest

from engine.integrations import client_check as ck
from tests.unit.llm.catalogue.test_api_compat import (  # noqa: F401  (fixtures: fake models)
    LOCAL_MODEL, app_client, fake_agent, text_chunks)

KEY = "sk-carlegid-0123456789abcdef"
MODEL = "qwen3-coder:30b"


def sse(events: list[tuple[str, dict]], done: bool = False) -> str:
    text = "".join((f"event: {name}\n" if name else "") + f"data: {json.dumps(data)}\n\n" for name, data in events)
    return text + ("data: [DONE]\n\n" if done else "")


def settings(key: str = KEY):
    return SimpleNamespace(integrations={"openai_api": {"api_key": key}},
                           server=SimpleNamespace(tls_enabled=False, engine_port=8780))


class FakeV1:
    """A /v1 server: the model list, then per protocol a text answer and a tool call, shaped by `call` (well formed,
    malformed, text only, cut) or `status` (an error); every request kept."""

    def __init__(self, models=(MODEL,), key=KEY, call="good", status=200, stream=True):
        self.models, self.key, self.call, self.status, self.stream = list(models), key, call, status, stream
        self.requests: list[tuple[str, dict, dict]] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        self.requests.append((request.url.path, dict(request.headers), body))
        if request.headers.get("authorization") != f"Bearer {self.key}":
            return httpx.Response(401, json={"detail": "Invalid API key"})
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": name} for name in self.models]})
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "the model is not loaded"}})
        protocol = {"/v1/chat/completions": "chat", "/v1/responses": "responses", "/v1/messages": "messages"}
        kind = protocol[request.url.path]
        tool = bool(body.get("tools"))
        if not self.stream:
            return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}]})
        return httpx.Response(200, text=getattr(self, kind)(tool), headers={"content-type": "text/event-stream"})

    def arguments(self) -> str:
        return {"good": '{"path": "README.md"}', "bad_json": '{"path": "READ', "no_path": "{}"}.get(self.call, "{}")

    def chat(self, tool: bool) -> str:
        if not tool or self.call in ("text", "cut"):
            finish = "length" if self.call == "cut" else "stop"
            return sse([("", {"choices": [{"delta": {"content": "O"}}]}),
                        ("", {"choices": [{"delta": {"content": "K"}, "finish_reason": finish}]})], done=True)
        args = self.arguments()
        first = {"index": 0, "id": "call_1", "type": "function", "function": {"name": "read_file", "arguments": ""}}
        return sse([("", {"choices": [{"delta": {"tool_calls": [first]}}]}),
                    ("", {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": args[:5]}}]}}]}),
                    ("", {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": args[5:]}}]},
                                       "finish_reason": "tool_calls"}]})], done=True)

    def responses(self, tool: bool) -> str:
        events = [("response.created", {"type": "response.created", "response": {"status": "in_progress"}})]
        if not tool or self.call == "text":
            events.append(("response.output_text.delta", {"type": "response.output_text.delta", "delta": "OK"}))
        else:
            events.append(("response.output_item.done", {"type": "response.output_item.done", "item": {
                "type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "read_file",
                "arguments": self.arguments()}}))
        return sse(events + [("response.completed", {"type": "response.completed",
                                                     "response": {"status": "completed"}})])

    def messages(self, tool: bool) -> str:
        events = [("message_start", {"type": "message_start", "message": {"role": "assistant"}})]
        if not tool or self.call == "text":
            events += [("content_block_start", {"type": "content_block_start", "index": 0,
                                                "content_block": {"type": "text", "text": ""}}),
                       ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                                "delta": {"type": "text_delta", "text": "OK"}})]
            reason = "end_turn"
        else:
            args = self.arguments()
            events += [("content_block_start", {"type": "content_block_start", "index": 1, "content_block": {
                           "type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {}}}),
                       ("content_block_delta", {"type": "content_block_delta", "index": 1,
                                                "delta": {"type": "input_json_delta", "partial_json": args[:4]}}),
                       ("content_block_delta", {"type": "content_block_delta", "index": 1,
                                                "delta": {"type": "input_json_delta", "partial_json": args[4:]}})]
            reason = "tool_use"
        return sse(events + [("message_delta", {"type": "message_delta", "delta": {"stop_reason": reason}}),
                             ("message_stop", {"type": "message_stop"})])


def run(client_id: str, fake: FakeV1, model: str = MODEL, key: str = KEY) -> dict:
    return asyncio.run(ck.check(settings(key), client_id, model, transport=fake.transport()))


def steps(report: dict) -> dict[str, dict]:
    return {step["step"]: step for step in report["steps"]}


# --------------------------------------------------------------------------- #
# Each protocol, as its client sends it
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("client_id, path", [("continue", "/v1/chat/completions"), ("aider", "/v1/chat/completions"),
                                             ("codex", "/v1/responses"), ("claude_code", "/v1/messages")])
def test_a_working_client_answers_and_its_tool_call_comes_back_well_formed(client_id, path):
    fake = FakeV1()
    report = run(client_id, fake)
    assert (report["state"], report["ok"], report["model"], report["url"]) == ("ok", True, MODEL,
                                                                                "http://127.0.0.1:8780")
    found = steps(report)
    assert found["models"]["code"] == "listed"
    assert found["prompt"]["code"] == "answered" and found["prompt"]["text"] == "OK"
    assert found["tool"] == {**found["tool"], "code": "well_formed", "well_formed": True, "tool": "read_file",
                             "arguments": {"path": "README.md"}}
    for step in (found["prompt"], found["tool"]):
        assert isinstance(step["latency_ms"], int) and isinstance(step["first_token_ms"], int)
    sent = [(p, h, b) for p, h, b in fake.requests if p == path]
    assert len(sent) == 2 and all(h["authorization"] == f"Bearer {KEY}" and b["stream"] is True for _, h, b in sent)
    assert ("anthropic-version" in sent[0][1]) is (client_id == "claude_code")


def test_the_bodies_are_each_clients_own_with_small_limits():
    chat = ck.request_body("chat", MODEL, True)
    assert chat["max_tokens"] == ck.TOOL_MAX_TOKENS and chat["tools"][0]["function"]["name"] == "read_file"
    responses = ck.request_body("responses", MODEL, True)
    assert responses["max_output_tokens"] == 256 and responses["tools"][0]["type"] == "function"
    assert responses["input"][0]["content"][0]["type"] == "input_text" and responses["store"] is False
    messages = ck.request_body("messages", MODEL, False)
    assert messages["max_tokens"] == ck.PROMPT_MAX_TOKENS == 64 and "tools" not in messages
    assert ck.request_body("messages", MODEL, True)["tools"][0]["input_schema"]["required"] == ["path"]


# --------------------------------------------------------------------------- #
# What goes wrong, in words a step can carry
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("call, state, code, why", [
    ("bad_json", "bad", "malformed", "not valid JSON"), ("no_path", "bad", "malformed", "lack the required path"),
    ("text", "watch", "no_call", ""), ("cut", "watch", "cut", "")])
def test_a_tool_call_that_does_not_come_back_well(call, state, code, why):
    report = run("cline", FakeV1(call=call))
    tool = steps(report)["tool"]
    assert (report["state"], tool["state"], tool["code"]) == (state, state, code)
    assert why in tool["detail"]


def test_responses_and_messages_also_see_a_malformed_call():
    assert steps(run("codex", FakeV1(call="bad_json")))["tool"]["code"] == "malformed"
    assert steps(run("claude_code", FakeV1(call="no_path")))["tool"]["code"] == "malformed"
    assert steps(run("claude_code", FakeV1(call="text")))["tool"]["code"] == "no_call"


def test_a_refused_key_or_an_unlisted_model_skips_the_model_calls():
    fake = FakeV1()
    refused = run("continue", fake, key="sk-wrong")
    assert [(s["step"], s["state"], s["code"]) for s in refused["steps"]] == [
        ("models", "bad", "key_refused"), ("prompt", "skipped", "skipped"), ("tool", "skipped", "skipped")]
    assert refused["state"] == "bad" and not refused["ok"]
    assert [path for path, _, _ in fake.requests] == ["/v1/models"]           # nothing else was sent
    assert steps(run("continue", FakeV1(models=["other:1b"])))["models"]["code"] == "not_listed"


def test_an_engine_error_and_an_unreachable_engine():
    error = steps(run("codex", FakeV1(status=503)))
    assert (error["prompt"]["code"], error["prompt"]["detail"], error["prompt"]["status"]) == (
        "error", "the model is not loaded", 503)

    def down(request):
        raise httpx.ConnectError("refused")
    report = asyncio.run(ck.check(settings(), "continue", MODEL, transport=httpx.MockTransport(down)))
    assert steps(report)["models"]["code"] == "unreachable" and report["state"] == "bad"


def test_a_server_that_does_not_stream_is_read_too():
    assert steps(run("continue", FakeV1(stream=False)))["prompt"]["text"] == "OK"


def test_the_agent_model_never_sends_the_tool_call_and_acp_clients_only_check_their_launcher(monkeypatch):
    fake = FakeV1(models=["carlegid"])
    report = run("opencode", fake, model="")
    assert report["model"] == "carlegid" and steps(report)["tool"]["code"] == "agent" and report["state"] == "watch"
    assert [path for path, _, _ in fake.requests] == ["/v1/models", "/v1/chat/completions"]
    monkeypatch.setattr(ck, "acp_command", lambda: {"command": "/usr/bin/carlegid", "args": ["acp"], "installed": True})
    zed = asyncio.run(ck.check(settings(), "zed", ""))
    assert zed["protocol"] == "acp" and [(s["step"], s["code"], s["detail"]) for s in zed["steps"]] == [
        ("launcher", "found", "/usr/bin/carlegid acp")] and zed["ok"]
    with pytest.raises(ValueError):
        asyncio.run(ck.check(settings(), "notepad", ""))


def test_the_stream_reader_and_the_verdict():
    async def lines():
        for line in ["event: x", "data: {\"a\": 1}", "", "data: not json", "", "data: [DONE]", "", "data: {}", ""]:
            yield line

    async def read():
        return [item async for item in ck.sse_events(lines())]
    assert asyncio.run(read()) == [("x", {"a": 1}), ("", {"unparsed": "not json"})]
    assert ck.verdict([{"state": "ok"}, {"state": "skipped"}]) == "ok"
    assert ck.verdict([{"state": "ok"}, {"state": "watch"}, {"state": "bad"}]) == "bad"
    assert ck.verdict([{"state": "skipped"}]) == "watch"
    assert ck.well_formed({"name": "read_file", "id": "", "arguments": '{"path": "a"}'})[0] is False   # no id


# --------------------------------------------------------------------------- #
# Through CarlEgid's own /v1 routes and the owner's route
# --------------------------------------------------------------------------- #

@pytest.fixture()
def engine(app_client, monkeypatch):
    from engine.api.routes.system import health as routes_health

    app = app_client.app_ref
    monkeypatch.setattr(routes_health, "PROBE_TRANSPORT", httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)))
    return app_client


@pytest.mark.parametrize("client_id", ["codex", "claude_code"])
def test_the_engines_own_responses_and_messages_routes_pass_the_check(engine, client_id):
    call = {"name": "read_file", "arguments": {"path": "README.md"}}
    engine.fake.scripts += [text_chunks("OK"), text_chunks(calls=[call], reason="stop")]
    report = engine.post("/api/system/client-configs/check", json={"client": client_id, "model": LOCAL_MODEL}).json()
    assert [(s["step"], s["code"]) for s in report["steps"]] == [("models", "listed"), ("prompt", "answered"),
                                                                 ("tool", "well_formed")], json.dumps(report["steps"])
    assert report["state"] == "ok" and steps(report)["prompt"]["text"] == "OK"
    prompt, tool = engine.fake.calls[-2:]
    assert not prompt["tools"] and tool["tools"][0]["function"]["name"] == "read_file"
    assert prompt["options"]["num_predict"] == ck.PROMPT_MAX_TOKENS and tool["options"]["num_predict"] == 256


@pytest.fixture()
def ollama_v1(engine, monkeypatch):
    """Ollama's own /v1/chat/completions on a loopback port: the engine forwards a local model's request there."""
    fake, seen = FakeV1(key="ignored"), []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):                                    # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            data = fake.chat(bool(body.get("tools"))).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(engine.app_ref.state.services.settings.ollama, "base_url",
                        f"http://127.0.0.1:{server.server_address[1]}")
    yield seen
    server.shutdown()
    server.server_close()


def test_the_engines_chat_completions_route_passes_the_check(engine, ollama_v1):
    report = engine.post("/api/system/client-configs/check", json={"client": "continue", "model": LOCAL_MODEL}).json()
    assert [(s["step"], s["code"]) for s in report["steps"]] == [("models", "listed"), ("prompt", "answered"),
                                                                 ("tool", "well_formed")], json.dumps(report["steps"])
    prompt, tool = ollama_v1                                  # the client's own body, as forwarded to Ollama
    assert prompt["max_tokens"] == 64 and "tools" not in prompt and prompt["stream"] is True
    assert tool["tools"][0]["function"]["parameters"]["required"] == ["path"]


def test_the_route_with_the_agent_model_and_an_unknown_client(engine, monkeypatch):
    fake_agent(engine.app_ref, monkeypatch, pieces=("OK",))
    report = engine.post("/api/system/client-configs/check", json={"client": "cline"}).json()
    assert report["model"] == "carlegid" and steps(report)["prompt"]["code"] == "answered"
    assert steps(report)["tool"]["code"] == "agent" and report["state"] == "watch"
    unknown = engine.post("/api/system/client-configs/check", json={"client": "notepad"})
    assert unknown.status_code == 404 and "notepad" in unknown.json()["detail"]
