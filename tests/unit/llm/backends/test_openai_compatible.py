"""
The OpenAI-compatible backend (remote_models, engine/llm/backends/openai_compatible) against a fake server behind an
httpx MockTransport (no network): streamed chunks with tool calls and usage, the wire format (prefix extensions, only
OpenAI options), the failures and rate limits, the model list, the context window, and the model client routing to it.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from engine.llm.backends.ollama_client import ContextOverflowError, OllamaClient
from engine.llm.backends.openai_compatible import OpenAICompatibleBackend, errors
from engine.llm.backends.openai_compatible.endpoints import endpoints, model_name, split_name

BASE = "https://api.example.test/v1"
KEY = "sk-test-0123456789"


def section(**entry) -> SimpleNamespace:
    return SimpleNamespace(enabled=True, endpoints={"work": {"models": ["coder-x"], "list_models": False, **entry}})


def sse(*chunks, done=True) -> bytes:
    lines = [f"data: {json.dumps(chunk)}\n\n" for chunk in chunks]
    return ("".join(lines) + (": keep-alive\n\ndata: [DONE]\n\n" if done else "")).encode()


def delta(content=None, calls=None, finish=None, reasoning=None) -> dict:
    piece: dict = {}
    if content is not None:
        piece["content"] = content
    if calls is not None:
        piece["tool_calls"] = calls
    if reasoning is not None:
        piece["reasoning"] = reasoning
    return {"choices": [{"index": 0, "delta": piece, "finish_reason": finish}]}


USAGE = {"choices": [], "usage": {"prompt_tokens": 812, "completion_tokens": 34,
                                  "prompt_tokens_details": {"cached_tokens": 640}}}


class FakeServer:
    """Answers POST /chat/completions with the next scripted response and GET /models with a list."""

    def __init__(self, *responses, models=None):
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []
        self.models = models or {"data": [{"id": "coder-x", "context_length": 131072}, {"id": "other"}]}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "GET" and request.url.path.endswith("/models"):
            return httpx.Response(200, json=self.models)
        answer = self.responses.pop(0) if self.responses else sse(delta("ok"), delta(finish="stop"), USAGE)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=answer)

    def bodies(self) -> list[dict]:
        return [json.loads(r.content) for r in self.requests if r.method == "POST"]


def backend_for(server: FakeServer, ollama=None, **entry) -> OpenAICompatibleBackend:
    return OpenAICompatibleBackend(section(**entry), ollama, default_context=16384, credentials=lambda name: (BASE, KEY),
                                   transport=httpx.MockTransport(server.handler))


async def collect(stream) -> list[dict]:
    return [chunk async for chunk in stream]


MESSAGES = [{"role": "system", "content": "You are a coding agent."}, {"role": "user", "content": "Fix the bug."}]
TOOLS = [{"type": "function", "function": {"name": "read_file", "description": "Read a file",
                                           "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                                                          "required": ["path"]}}}]


# --------------------------------------------------------------------------- #
# Names and settings
# --------------------------------------------------------------------------- #

def test_names_and_endpoints():
    assert model_name("gpt-4.1", "work") == "gpt-4.1@work" and split_name("gpt-4.1@work") == ("gpt-4.1", "work")
    assert split_name("qwen3:8b") is None and split_name("hf.co/x/y:q4") is None and split_name("a@Bad!") is None
    assert endpoints(SimpleNamespace(enabled=False, endpoints={"work": {}})) == {}
    parsed = endpoints(SimpleNamespace(enabled=True, endpoints={"work": {"router": True, "unknown": 1}, "Bad Name": {}}))
    assert list(parsed) == ["work"] and parsed["work"].router


# --------------------------------------------------------------------------- #
# Streaming
# --------------------------------------------------------------------------- #

def test_stream_maps_content_reasoning_tool_calls_and_usage():
    server = FakeServer(sse(
        delta(reasoning="look at the parser"), delta("I will read "), delta("the file."),
        delta(calls=[{"index": 0, "id": "call_abc", "type": "function",
                      "function": {"name": "read_file", "arguments": "{\"pa"}}]),
        delta(calls=[{"index": 0, "function": {"arguments": "th\": \"src/app.py\"}"}}]),
        delta(calls=[{"index": 1, "id": "call_def", "function": {"name": "run_tests", "arguments": "{}"}}]),
        delta(finish="tool_calls"), USAGE))
    backend = backend_for(server)
    chunks = asyncio.run(collect(backend.chat_stream("coder-x@work", MESSAGES, TOOLS, options={"num_ctx": 32768})))
    text = "".join(c["message"].get("content") or "" for c in chunks if not c["done"])
    assert text == "I will read the file."
    assert any(c["message"].get("thinking") == "look at the parser" for c in chunks)
    final = chunks[-1]
    assert final["done"] and final["done_reason"] == "stop"
    assert final["message"]["tool_calls"] == [{"function": {"name": "read_file", "arguments": {"path": "src/app.py"}}},
                                              {"function": {"name": "run_tests", "arguments": {}}}]
    assert final["prompt_eval_count"] == 812 and final["eval_count"] == 34 and final["prompt_cached_tokens"] == 640
    request = server.requests[0]
    assert str(request.url) == f"{BASE}/chat/completions" and request.headers["authorization"] == f"Bearer {KEY}"


def test_payload_has_only_openai_fields_and_extends_the_previous_request():
    server = FakeServer()
    backend = backend_for(server)
    options = {"num_ctx": 32768, "temperature": 0.5, "top_p": 0.8, "top_k": 20, "repeat_penalty": 1.05,
               "num_predict": 512}
    asyncio.run(collect(backend.chat_stream("coder-x@work", MESSAGES, TOOLS, think=True, options=options)))
    step2 = MESSAGES + [
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_file",
                                                                          "arguments": {"path": "a.py"}}}]},
        {"role": "tool", "content": "print(1)", "tool_name": "read_file"}]
    asyncio.run(collect(backend.chat_stream("coder-x@work", step2, TOOLS, options=options)))
    first, second = server.bodies()
    assert first["model"] == "coder-x" and first["stream"] and first["stream_options"] == {"include_usage": True}
    assert {k: first[k] for k in ("temperature", "top_p", "max_tokens")} == {"temperature": 0.5, "top_p": 0.8,
                                                                               "max_tokens": 512}
    for absent in ("num_ctx", "top_k", "repeat_penalty", "cache_prompt", "chat_template_kwargs", "options", "think",
                   "reasoning_effort", "enable_thinking"):         # a remote provider: no reasoning field
        assert absent not in first
    assert first["tools"][0]["function"]["name"] == "read_file"
    # prompt-cache contract: the second request is the first one plus new messages, byte for byte
    assert second["messages"][:len(first["messages"])] == first["messages"]
    assistant, tool = second["messages"][-2:]
    assert assistant["tool_calls"][0]["id"] == tool["tool_call_id"] == "call_1" and "name" not in tool
    assert json.loads(assistant["tool_calls"][0]["function"]["arguments"]) == {"path": "a.py"}


def test_non_streamed_chat_and_a_server_that_ignores_stream():
    answer = {"choices": [{"message": {"content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{\"path\": \"x\"}"}}]},
        "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 50, "completion_tokens": 5}}
    server = FakeServer(httpx.Response(200, json=answer), httpx.Response(200, json=answer))
    backend = backend_for(server)
    message = asyncio.run(backend.chat("coder-x@work", MESSAGES, TOOLS))
    assert message["tool_calls"] == [{"function": {"name": "read_file", "arguments": {"path": "x"}}}]
    assert server.bodies()[0]["stream"] is False
    chunks = asyncio.run(collect(backend.chat_stream("coder-x@work", MESSAGES, TOOLS)))
    assert len(chunks) == 1 and chunks[0]["done"] and chunks[0]["prompt_eval_count"] == 50


# --------------------------------------------------------------------------- #
# Failures
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("status,kind", [(401, errors.AUTH), (403, errors.AUTH), (404, errors.NOT_FOUND),
                                         (500, errors.SERVER), (503, errors.SERVER)])
def test_http_errors_are_mapped(status, kind):
    server = FakeServer(httpx.Response(status, json={"error": {"message": "nope"}}))
    with pytest.raises(errors.RemoteModelError) as raised:
        asyncio.run(collect(backend_for(server).chat_stream("coder-x@work", MESSAGES)))
    assert raised.value.kind == kind and raised.value.status == status and str(raised.value.text)


def test_a_short_rate_limit_is_waited_once_a_long_one_is_reported():
    server = FakeServer(httpx.Response(429, headers={"retry-after": "0"}, json={"error": "slow down"}))
    chunks = asyncio.run(collect(backend_for(server).chat_stream("coder-x@work", MESSAGES)))
    assert chunks[-1]["done"] and len(server.bodies()) == 2

    server = FakeServer(httpx.Response(429, headers={"retry-after": "120"}, json={"error": "slow down"}))
    with pytest.raises(errors.RemoteModelError) as raised:
        asyncio.run(collect(backend_for(server).chat_stream("coder-x@work", MESSAGES)))
    assert raised.value.kind == errors.RATE_LIMITED and raised.value.retry_after_s == 120
    assert len(server.bodies()) == 1


def test_stream_error_unreachable_and_context_overflow():
    server = FakeServer(sse(delta("half an "), {"error": {"message": "upstream died"}}, done=False))
    with pytest.raises(errors.RemoteModelError) as raised:
        asyncio.run(collect(backend_for(server).chat_stream("coder-x@work", MESSAGES)))
    assert raised.value.kind == errors.STOPPED

    server = FakeServer(httpx.ConnectError("refused"), httpx.ConnectError("refused"))
    with pytest.raises(errors.RemoteModelError) as raised:
        asyncio.run(collect(backend_for(server).chat_stream("coder-x@work", MESSAGES)))
    assert raised.value.kind == errors.UNREACHABLE

    server = FakeServer(httpx.Response(400, json={"error": {"code": "context_length_exceeded",
                                                            "message": "maximum context length is 8192 tokens"}}))
    with pytest.raises(ContextOverflowError):
        asyncio.run(collect(backend_for(server).chat_stream("coder-x@work", MESSAGES)))


def test_a_prompt_that_cannot_fit_is_refused_before_sending():
    server = FakeServer()
    backend = backend_for(server, context_window=2048)
    huge = [{"role": "user", "content": "word " * 20000}]
    with pytest.raises(ContextOverflowError):
        asyncio.run(collect(backend.chat_stream("coder-x@work", huge)))
    assert server.requests == []


def test_no_address_or_cleartext_to_the_internet_is_refused():
    server = FakeServer()
    backend = OpenAICompatibleBackend(section(), credentials=lambda name: ("", KEY),
                                      transport=httpx.MockTransport(server.handler))
    with pytest.raises(errors.RemoteModelError) as raised:
        asyncio.run(collect(backend.chat_stream("coder-x@work", MESSAGES)))
    assert raised.value.kind == errors.NOT_CONFIGURED
    backend = OpenAICompatibleBackend(section(), credentials=lambda name: ("http://api.example.com/v1", KEY),
                                      transport=httpx.MockTransport(server.handler))
    with pytest.raises(errors.RemoteModelError) as raised:
        asyncio.run(collect(backend.chat_stream("coder-x@work", MESSAGES)))
    assert raised.value.kind == errors.REFUSED_URL and server.requests == []


# --------------------------------------------------------------------------- #
# Model list and the model client
# --------------------------------------------------------------------------- #

def test_model_list_gives_the_provider_tag_and_the_context_window():
    server = FakeServer()
    backend = OpenAICompatibleBackend(SimpleNamespace(enabled=True, endpoints={"work": {"vision": True}}),
                                      default_context=16384, credentials=lambda name: (BASE, KEY),
                                      transport=httpx.MockTransport(server.handler))
    assert backend.model_infos() == []
    asyncio.run(backend.refresh())
    infos = {info.name: info for info in backend.model_infos()}
    assert set(infos) == {"coder-x@work", "other@work"}
    coder = infos["coder-x@work"]
    assert (coder.source, coder.provider, coder.context_length) == ("remote", "openai_compatible", 131072)
    assert coder.to_dict()["provider"] == "openai_compatible" and coder.has_tools and coder.has_vision
    assert coder.to_dict()["stays_local"] is False                    # an endpoint's model leaves this computer
    assert infos["other@work"].context_length == 16384                # not reported: the default context
    assert asyncio.run(backend.probe("work"))["ok"]

    broken = OpenAICompatibleBackend(section(list_models=True), credentials=lambda name: (BASE, KEY),
                                     transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    asyncio.run(broken.refresh())
    assert "work" in broken.errors and [i.name for i in broken.model_infos()] == ["coder-x@work"]


def test_the_model_client_sends_remote_names_to_the_backend_only():
    server = FakeServer(sse(delta("hello"), delta(finish="stop"), USAGE))
    client = OllamaClient("http://127.0.0.1:9")                     # never contacted (the network guard would fail)
    backend = backend_for(server, client)
    client.add_backend(backend)
    backend.model_infos()
    assert client.max_context("coder-x@work") == 16384
    chunks = asyncio.run(collect(client.chat_stream("coder-x@work", MESSAGES)))
    assert chunks[-1]["done"] and client.served_by["coder-x@work"] == "openai_compatible"
    reply, usage = asyncio.run(client.chat_usage("coder-x@work", MESSAGES))
    assert reply["content"] == "ok" and usage["eval_count"] == 34
    assert not backend.handles("qwen3:8b") and not backend.handles("coder-x@home")


def test_the_gate_runs_before_every_request_and_a_refusal_sends_nothing():
    server = FakeServer()
    backend = backend_for(server)
    seen = []

    async def refuse(model, destination):
        seen.append((model, destination))
        raise RuntimeError("refused")

    backend.gate = refuse
    with pytest.raises(RuntimeError):
        asyncio.run(collect(backend.chat_stream("coder-x@work", MESSAGES)))
    with pytest.raises(RuntimeError):
        asyncio.run(backend.chat("coder-x@work", MESSAGES))
    assert seen == [("coder-x@work", f"coder-x, {BASE}")] * 2 and server.requests == []
