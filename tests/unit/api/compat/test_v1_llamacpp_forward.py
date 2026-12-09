"""
/v1 for the models CarlEgid's own llama-server serves (engine/api/compat/local_forward.py), offline: the server is an
httpx mock, the backend a stub.

  - an Ollama model switched on for llama-server goes to the server (Ollama never loads a second copy), a request with
    images and a model not switched on stay on Ollama;
  - when no server can start, the request goes to Ollama (JSON and stream), and a local GGUF gets a clear error;
  - Ollama's way of switching thinking off (reasoning_effort "none") reaches the server's template;
  - a request with tools (a coding harness) starts the server as kind CODE (the drafter rule), one without tools of
    no kind, a turn's own kind kept; /v1/responses and /v1/messages (stream_local_model) the same.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from types import SimpleNamespace

import httpx
from fastapi.responses import JSONResponse, StreamingResponse

from engine.api.compat import local_forward as lf
from engine.api.compat import openai as compat_openai
from engine.api.compat.common import stream_local_model
from engine.llm.backends.llamacpp.common import BackendBusy, LocalModelUnavailable
from engine.llm.context import request_kind


class StubBackend:
    def __init__(self, enabled=("qwen3.5:9b",), local=("mine:27b",), fail=None):
        self.enabled, self.local, self.fail, self.sessions = set(enabled), set(local), fail, []
        self.kinds: list = []                          # the request kind each session (a server start) saw

    def local_model(self, model):
        return object() if model in self.local else None

    def handles(self, model, messages=None):
        return model in self.local or model in self.enabled

    @contextlib.asynccontextmanager
    async def local_session(self, model, messages=None, tools=None, max_tokens=0):
        self.sessions.append(model)
        self.kinds.append(request_kind.current())
        if self.fail is not None:
            raise self.fail
        yield "http://server", {}


def services(backend):
    return SimpleNamespace(llamacpp=backend, settings=SimpleNamespace(llamacpp=SimpleNamespace(request_timeout_s=5)))


def fake_server(monkeypatch, sent: list):
    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sent.append((request.url.path, body))
        if body.get("stream"):
            return httpx.Response(200, content=b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json={"choices": [{"message": {"content": "from llama-server"}}]})

    monkeypatch.setattr(lf, "make_client", lambda *_, **kw: httpx.AsyncClient(transport=httpx.MockTransport(answer)))


def chat(model="qwen3.5:9b", **extra) -> dict:
    return {"model": model, "messages": [{"role": "user", "content": "hello"}], **extra}


async def collect(response: StreamingResponse) -> bytes:
    return b"".join([chunk async for chunk in response.body_iterator])


def test_which_requests_the_server_takes():
    view = services(StubBackend())
    assert lf.served_by_llamacpp(view, chat()) and lf.served_by_llamacpp(view, chat("mine:27b"))
    picture = [{"role": "user", "content": [{"type": "text", "text": "what is it?"},
                                            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}}]}]
    assert not lf.served_by_llamacpp(view, {"model": "qwen3.5:9b", "messages": picture})      # vision: Ollama
    assert lf.served_by_llamacpp(view, {"model": "mine:27b", "messages": picture})            # Ollama lacks it
    assert not lf.served_by_llamacpp(view, chat("llama3.2:3b")) and not lf.served_by_llamacpp(view, chat(""))
    assert not lf.served_by_llamacpp(SimpleNamespace(llamacpp=None), chat())


def test_a_switched_on_model_is_answered_by_the_server(monkeypatch):
    sent = []
    fake_server(monkeypatch, sent)

    async def ollama():
        raise AssertionError("Ollama must not be asked")
    answer = asyncio.run(lf.forward_to_local(chat(reasoning_effort="none"), services(StubBackend()), fallback=ollama))
    assert json.loads(answer.body)["choices"][0]["message"]["content"] == "from llama-server"
    path, body = sent[0]
    assert path == "/v1/chat/completions" and body["chat_template_kwargs"] == {"enable_thinking": False}
    asyncio.run(lf.forward_to_local(chat(chat_template_kwargs={"enable_thinking": True}, reasoning_effort="none"),
                                    services(StubBackend())))
    assert sent[1][1]["chat_template_kwargs"] == {"enable_thinking": True}                  # the client's own wins


def test_no_server_goes_to_ollama_and_a_local_gguf_fails_clearly(monkeypatch):
    sent, asked = [], []
    fake_server(monkeypatch, sent)

    async def ollama_json():
        asked.append("json")
        return JSONResponse({"choices": [{"message": {"content": "from ollama"}}]})

    async def ollama_stream():
        asked.append("stream")

        async def chunks():
            yield b'data: {"choices":[{"delta":{"content":"ollama"}}]}\n\n'
        return StreamingResponse(chunks(), media_type="text/event-stream")

    busy = services(StubBackend(fail=BackendBusy("the server is busy")))
    answer = asyncio.run(lf.forward_to_local(chat(), busy, fallback=ollama_json))
    assert json.loads(answer.body)["choices"][0]["message"]["content"] == "from ollama"
    streamed = asyncio.run(lf.forward_to_local(chat(stream=True), busy, fallback=ollama_stream))
    assert b"ollama" in asyncio.run(collect(streamed)) and asked == ["json", "stream"] and not sent

    missing = services(StubBackend(fail=LocalModelUnavailable("mine:27b (llama-server): GGUF not readable")))
    answer = asyncio.run(lf.forward_to_local(chat("mine:27b"), missing))
    assert answer.status_code == 503 and "GGUF not readable" in json.loads(answer.body)["error"]["message"]
    no_fallback = asyncio.run(lf.forward_to_local(chat(stream=True), busy))
    assert b"busy" in asyncio.run(collect(no_fallback)) and asked == ["json", "stream"]


def test_the_route_sends_a_switched_on_model_to_the_server_after_the_context_check(monkeypatch):
    calls = []

    async def local(body, view, path="/v1/chat/completions", fallback=None):
        calls.append(("local", body["model"], fallback is not None))
        return "server"

    async def too_long(body, view):
        calls.append(("check", body["model"]))
        return None
    monkeypatch.setattr(compat_openai, "forward_to_local", local)
    monkeypatch.setattr(compat_openai, "_too_long_for_model", too_long)
    view = services(StubBackend())
    assert asyncio.run(compat_openai._to_llamacpp(chat(), view)) == "server"
    assert asyncio.run(compat_openai._to_llamacpp(chat("mine:27b"), view)) == "server"
    assert calls == [("check", "qwen3.5:9b"), ("local", "qwen3.5:9b", True), ("local", "mine:27b", False)]


TOOLS = [{"type": "function", "function": {"name": "read_file", "parameters": {"type": "object"}}}]


def test_a_request_with_tools_starts_the_server_as_code(monkeypatch):
    sent = []
    fake_server(monkeypatch, sent)
    backend = StubBackend()
    asyncio.run(lf.forward_to_local(chat(tools=TOOLS), services(backend)))               # OpenCode, Hermes, pi
    asyncio.run(collect(asyncio.run(lf.forward_to_local(chat(tools=TOOLS, stream=True), services(backend)))))
    asyncio.run(lf.forward_to_local(chat(), services(backend)))                         # no tools: no kind (mean)
    asyncio.run(lf.forward_to_local(chat(tools=[]), services(backend)))

    async def in_a_turn():
        request_kind.set_kind(request_kind.EDIT)                    # a turn's own kind is kept
        return await lf.forward_to_local(chat(tools=TOOLS), services(backend))
    asyncio.run(in_a_turn())
    assert backend.kinds == [request_kind.CODE, request_kind.CODE, None, None, request_kind.EDIT]
    assert request_kind.current() is None                           # nothing leaks out of the request


def test_responses_and_messages_with_tools_are_code_too():
    seen = []

    async def chat_stream(model, messages, tools=None, think=None, options=None):
        seen.append(request_kind.current())
        yield {"message": {"content": "ok"}, "done": True, "eval_count": 1}

    view = SimpleNamespace(ollama=SimpleNamespace(chat_stream=chat_stream))

    async def answer(tools):
        return [piece async for piece in stream_local_model(view, "qwen3.5:9b", [], tools, None, {})]
    asyncio.run(answer(TOOLS))
    asyncio.run(answer(None))
    assert seen == [request_kind.CODE, None]
