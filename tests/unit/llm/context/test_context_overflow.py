"""
Silent context truncation (the user's decision: warn, never cut silently):
  - num_ctx is never above the model's maximum (call_context.fitted_context, OllamaClient._fit_options);
  - a prompt that cannot fit even the maximum with room for an answer is NOT sent: ContextOverflowError with a clear
    message (chat turns: an error event; compatible API: a 400 in the client's error format);
  - the learned token correction survives a restart (data/token_calibration.json);
  - a short status when older messages are folded into the summary at the start of a turn, once, never in a prompt;
  - ollama.context_overflow_guard: false restores the previous behaviour.
No real model is loaded: Ollama is an httpx MockTransport or a fake.
"""

from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.api.compat.common import check_fits_model
from engine.llm.context import call_context
from engine.llm.context import context_builder as cb
from engine.llm.context.context_builder import (
    configure_token_calibration, observe_prompt_tokens, reset_token_calibration, token_factor,
)
from engine.llm.residency.memory_planner import GpuMemory
from engine.llm.catalogue.model_registry import ModelInfo, ModelRegistry
from engine.llm.backends.ollama_client import ContextOverflowError, OllamaClient

MODEL = "fake-main:7b"
FOLD_NOTICE = "Older messages folded into the summary"


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture(autouse=True)
def clean_calibration():
    reset_token_calibration()
    yield
    reset_token_calibration()


def words(tokens: int) -> str:
    """Text of about `tokens` estimated tokens."""
    return "word " * int(tokens * cb.CHARS_PER_TOKEN / 5)


class FakeOllamaHttp:
    def __init__(self):
        self.chats: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        payload = json.loads(request.content)
        self.chats.append(payload)
        done = {"model": payload["model"], "done": True, "message": {"role": "assistant", "content": "ok"},
                "prompt_eval_count": 0, "eval_count": 2}
        if payload.get("stream"):
            return httpx.Response(200, content=(json.dumps(done) + "\n").encode())
        return httpx.Response(200, json=done)

    def client(self) -> OllamaClient:
        client = OllamaClient("http://ollama.test")
        http = httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
        client._client = lambda: http
        return client


# --------------------------------------------------------------------------- #
# Guards of the client
# --------------------------------------------------------------------------- #

def test_fitted_context_is_capped_at_the_model_maximum():
    assert call_context.fitted_context(15500, 1024, explicit=16384) == 24576                  # unchanged without a cap
    assert call_context.fitted_context(15500, 1024, explicit=16384, maximum=16384) == 16384
    assert call_context.fitted_context(500, 100, maximum=4096) == 4096                        # below MIN_SIDE_CONTEXT
    assert call_context.fitted_context(1000, 1024, loaded=8192, maximum=32768) == 8192
    assert not call_context.overflows(10_000, None)                                           # unknown maximum
    assert not call_context.overflows(8192 - call_context.MIN_REPLY_TOKENS, 8192)
    assert call_context.overflows(8192 - call_context.MIN_REPLY_TOKENS + 1, 8192)


def test_a_prompt_too_long_for_the_model_is_not_sent():
    fake = FakeOllamaHttp()
    client = fake.client()
    client.note_model_context(MODEL, 4096)
    messages = [{"role": "user", "content": words(6000)}]
    with pytest.raises(ContextOverflowError) as raised:
        run(client.chat(MODEL, messages))
    assert fake.chats == []                                                   # nothing reached Ollama
    error = raised.value
    assert error.maximum == 4096 and error.prompt_tokens > 4096
    assert "Prompt is too long" in error.text and "/compact" in error.text and error.text.key   # localizable
    with pytest.raises(ContextOverflowError):
        async def consume():
            async for _ in client.chat_stream(MODEL, messages):
                pass
        run(consume())
    assert fake.chats == []


def test_a_call_that_fits_the_maximum_but_not_its_whole_answer_is_capped():
    fake = FakeOllamaHttp()
    client = fake.client()
    client.note_model_context(MODEL, 8192)
    run(client.chat(MODEL, [{"role": "user", "content": words(6000)}], options={"num_predict": 4096}))
    options = fake.chats[-1]["options"]
    assert options["num_ctx"] == 8192                                         # never above the model maximum
    prompt = call_context.prompt_tokens(MODEL, [{"role": "user", "content": words(6000)}])
    assert options["num_predict"] == 8192 - prompt                            # the answer gets the room left


def test_a_call_that_fits_is_unchanged_by_the_guard():
    fake = FakeOllamaHttp()
    client = fake.client()
    client.note_model_context(MODEL, 32768)
    run(client.chat(MODEL, [{"role": "user", "content": "hello"}], options={"num_ctx": 16384}))
    assert fake.chats[-1]["options"] == {"num_ctx": 16384}                    # no num_predict added


def test_guard_off_restores_the_previous_behaviour():
    fake = FakeOllamaHttp()
    client = fake.client()
    client.note_model_context(MODEL, 4096)
    client.context_guard = False
    run(client.chat(MODEL, [{"role": "user", "content": words(6000)}]))
    options = fake.chats[-1]["options"]
    assert options["num_ctx"] > 4096 and "num_predict" not in options        # as before: no cap, no refusal


def test_the_registry_tells_the_client_the_model_maximum(tmp_path):
    class ShowingClient:
        def __init__(self):
            self.noted = {}

        async def list_models(self):
            return [{"name": MODEL, "size": 1, "details": {}}]

        async def show_model(self, name):
            return {"capabilities": ["completion"], "model_info": {"llama.context_length": 4096}}

        def note_model_context(self, name, tokens):
            self.noted[name] = tokens

    client = ShowingClient()
    run(ModelRegistry(client, tmp_path / "models").refresh())
    assert client.noted == {MODEL: 4096}


# --------------------------------------------------------------------------- #
# Learned token correction kept across restarts
# --------------------------------------------------------------------------- #

def test_token_calibration_is_saved_and_loaded_again(tmp_path):
    path = tmp_path / "data" / "token_calibration.json"
    configure_token_calibration(path)
    observe_prompt_tokens(MODEL, 1000, 1300)
    assert token_factor(MODEL) == pytest.approx(1.3)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["models"][MODEL] == [1.3]
    # A ratio below the current factor does not change it: the file is not rewritten
    stamp = path.stat().st_mtime_ns
    observe_prompt_tokens(MODEL, 1000, 1100)
    assert path.stat().st_mtime_ns == stamp
    # Restart: memory empty, the file brings the factor back
    reset_token_calibration()
    assert token_factor(MODEL) == 1.0
    configure_token_calibration(path)
    assert token_factor(MODEL) == pytest.approx(1.3)


def test_a_broken_calibration_file_is_ignored(tmp_path):
    path = tmp_path / "token_calibration.json"
    path.write_text("{not json", encoding="utf-8")
    configure_token_calibration(path)
    assert token_factor(MODEL) == 1.0
    path.write_text(json.dumps({"models": {MODEL: ["x", 99, True, 1.4]}}), encoding="utf-8")
    configure_token_calibration(path)
    assert token_factor(MODEL) == pytest.approx(1.4)                          # only the plausible ratio is kept


def test_the_engine_keeps_the_calibration_under_data(services):
    path = services.settings.paths.data_dir / "token_calibration.json"
    observe_prompt_tokens(MODEL, 1000, 1500)
    assert json.loads(path.read_text(encoding="utf-8"))["models"][MODEL] == [1.5]
    assert services.ollama.context_guard is True


# --------------------------------------------------------------------------- #
# Compatibility API: a proper error the client can show
# --------------------------------------------------------------------------- #

def test_check_fits_model_raises_a_400():
    class Services:
        ollama = OllamaClient("http://ollama.test")

    model = ModelInfo(name=MODEL, context_length=4096)
    check_fits_model(Services, model, [{"role": "user", "content": "short"}], None)
    with pytest.raises(HTTPException) as raised:
        check_fits_model(Services, model, [{"role": "user", "content": words(6000)}], None)
    assert raised.value.status_code == 400 and "Prompt is too long" in raised.value.detail
    Services.ollama.context_guard = False
    check_fits_model(Services, model, [{"role": "user", "content": words(6000)}], None)


def test_a_huge_max_tokens_never_asks_for_more_context_than_the_model_has():
    """A client's max_tokens of a billion: num_ctx and num_predict stay within the model's largest context."""
    from types import SimpleNamespace

    from engine.api.compat.common import model_options

    class Planner:
        async def options_for(self, model, window, min_ctx):
            raise RuntimeError("planner unavailable")          # the fallback path sizes the context from the request

    class Services:
        ollama = OllamaClient("http://ollama.test")
        memory_planner = Planner()
        settings = SimpleNamespace(ollama=SimpleNamespace(num_ctx=2048))
        context_builder = SimpleNamespace(context_window=lambda model: 4096)

    model = ModelInfo(name=MODEL, context_length=4096)
    options = asyncio.run(model_options(Services, model, [{"role": "user", "content": "hi"}], None, 10**9, {}))
    assert options["num_ctx"] == 4096 and options["num_predict"] == 4096


@pytest.fixture()
def compat_client(isolated_settings, monkeypatch):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        services = app.state.services
        model = ModelInfo(name=MODEL, capabilities=["completion", "tools"], context_length=4096, size_bytes=1)
        sent = []

        async def list_models():
            return [model]

        async def get(name):
            return model if name == MODEL else None

        async def chat_stream(*args, **kwargs):
            sent.append(args)
            yield {"done": True, "message": {}}

        monkeypatch.setattr(services.models, "list_models", list_models)
        monkeypatch.setattr(services.models, "get", get)
        monkeypatch.setattr(services.ollama, "chat_stream", chat_stream)
        client.sent = sent
        yield client


def test_compat_apis_refuse_a_request_too_long_for_the_model(compat_client):
    messages = [{"role": "user", "content": words(6000)}]
    anthropic = compat_client.post("/v1/messages", json={"model": MODEL, "max_tokens": 100, "messages": messages})
    assert anthropic.status_code == 400
    body = anthropic.json()
    assert body["type"] == "error" and body["error"]["type"] == "invalid_request_error"
    assert "Prompt is too long" in body["error"]["message"]
    responses = compat_client.post("/v1/responses", json={"model": MODEL, "input": words(6000)})
    assert responses.status_code == 400 and "Prompt is too long" in responses.json()["error"]["message"]
    openai = compat_client.post("/v1/chat/completions", json={"model": MODEL, "messages": messages})
    assert openai.status_code == 400
    assert openai.json()["error"]["code"] == "context_length_exceeded"
    assert compat_client.sent == []                                           # nothing forwarded to the model


# --------------------------------------------------------------------------- #
# Chat turns: the error event, and the fold notice (status only, never in a prompt)
# --------------------------------------------------------------------------- #

class FakeOllamaServer:
    def __init__(self, context: int = 16384):
        self.chat_requests: list[dict] = []
        self.context = context

    async def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content or b"{}") if request.method == "POST" else {}
        if path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": MODEL, "size": 5 << 30, "size_vram": 5 << 30,
                                                          "context_length": self.context}]})
        if path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[0.1 * (i + 1)] * 8 for i in range(len(body["input"]))]})
        if path == "/api/chat":
            self.chat_requests.append(body)
            if body.get("stream"):
                lines = [{"message": {"content": "Done."}, "done": False},
                         {"message": {"content": ""}, "done": True, "prompt_eval_count": 10, "eval_count": 5}]
                return httpx.Response(200, content="\n".join(json.dumps(line) for line in lines).encode())
            return httpx.Response(200, json={"message": {"content": "Short title"}})
        return httpx.Response(200, json={})

    def main_requests(self) -> list[dict]:
        return [r for r in self.chat_requests if r.get("stream")]


def install(services, server: FakeOllamaServer, monkeypatch):
    services.ollama._http = httpx.AsyncClient(transport=httpx.MockTransport(server.handler))
    services.ollama._http_loop = asyncio.get_running_loop()
    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=server.context, size_bytes=5 << 30)
    services.models._cache = {MODEL: model}
    services.models._last_refresh = time.monotonic()
    services.ollama.note_model_context(MODEL, server.context)

    async def gpu():
        return GpuMemory(24 * 1024, 6 * 1024, 18 * 1024, True)

    monkeypatch.setattr("engine.llm.residency.memory_planner.planner.query_gpu_memory", gpu)
    services.residency._gpu_probe = gpu
    services.settings.memory.auto_extract = False
    services.recall = None
    services.settings.ollama.title_model = MODEL


async def drain(stream) -> list[dict]:
    return [json.loads(sse[6:]) async for sse in stream]


def turn(conversation_id, text) -> ChatTurnRequest:
    return ChatTurnRequest(conversation_id=conversation_id, message=text, model=MODEL, language="en")


@pytest.mark.asyncio
async def test_a_turn_too_long_for_the_model_ends_with_a_clear_error(services, monkeypatch):
    server = FakeOllamaServer()
    install(services, server, monkeypatch)
    runner = ChatRunner(services)
    events = await asyncio.wait_for(drain(runner.stream_turn(turn(None, words(20000)))), 30)
    errors = [e for e in events if e["type"] == "error"]
    assert errors and errors[-1]["text"].startswith("Prompt is too long")
    assert errors[-1]["key"].startswith("Prompt is too long: about {tokens} tokens")      # translatable
    assert server.main_requests() == []                                       # the turn sent nothing truncated
    assert events[-1]["type"] == "done"


def long_chat(services, pairs: int = 24) -> str:
    conversation = services.conversations.create_conversation(model=MODEL)
    for index in range(pairs):
        services.conversations.add_message(conversation["id"], "user", f"Question {index}: " + words(450))
        services.conversations.add_message(conversation["id"], "assistant", f"Answer {index}: " + words(450),
                                           model=MODEL)
    return conversation["id"]


@pytest.mark.asyncio
async def test_fold_notice_is_shown_once_and_never_sent_to_the_model(services, monkeypatch):
    # A window with room for more than one exchange: at 16384 the tool definitions leave ~1300 tokens of history,
    # one 450-word exchange plus a turn note, so the next turn may legitimately fold again (and show the notice)
    server = FakeOllamaServer(context=32768)
    install(services, server, monkeypatch)
    runner = ChatRunner(services)
    conversation_id = long_chat(services, pairs=40)

    first = await asyncio.wait_for(drain(runner.stream_turn(turn(conversation_id, "Next question please"))), 30)
    statuses = [e.get("text") for e in first if e["type"] == "status"]
    assert FOLD_NOTICE in statuses
    notice = next(e for e in first if e["type"] == "status" and e.get("text") == FOLD_NOTICE)
    assert notice["key"] == FOLD_NOTICE                                       # translatable
    await asyncio.wait_for(asyncio.gather(*runner._background), 20)

    # The next turn folds nothing new: no notice again
    second = await asyncio.wait_for(drain(runner.stream_turn(turn(conversation_id, "And one more"))), 30)
    assert FOLD_NOTICE not in [e.get("text") for e in second if e["type"] == "status"]
    await asyncio.wait_for(asyncio.gather(*runner._background), 20)
    # The notice is never part of what the model sees
    assert server.main_requests()
    assert all(FOLD_NOTICE not in json.dumps(request) for request in server.chat_requests)


@pytest.mark.asyncio
async def test_fold_notice_off_sends_the_same_prompt(services, monkeypatch):
    """The notice is a status of the chat only: the requests are byte-identical with it on or off."""
    server = FakeOllamaServer()
    install(services, server, monkeypatch)
    runner = ChatRunner(services)
    prompts = {}
    for notice_on in (True, False):
        services.settings.memory.fold_notice = notice_on
        conversation_id = long_chat(services)
        before = len(server.main_requests())
        events = await asyncio.wait_for(drain(runner.stream_turn(turn(conversation_id, "Next question please"))), 30)
        await asyncio.wait_for(asyncio.gather(*runner._background), 20)
        assert (FOLD_NOTICE in [e.get("text") for e in events if e["type"] == "status"]) is notice_on
        request = server.main_requests()[before]
        prompts[notice_on] = [m for m in request["messages"] if m["role"] != "system"]
    # The history window (everything after the system prompt, without the clock: the time markers of the messages and
    # the time lines of the turn note) is the same
    def strip(messages):
        return [{**m, "content": m["content"].split("] ", 1)[-1].split("\n\n[Context provided by the system")[0]}
                for m in messages]

    assert prompts[True] and strip(prompts[True]) == strip(prompts[False])
