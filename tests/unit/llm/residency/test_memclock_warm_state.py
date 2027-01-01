"""
Memory clock of the chat bar (engine/llm/residency/warm_state.py, GET /api/conversations/{id}/warm-state), with a mocked
Ollama (httpx.MockTransport): nothing reaches a real server and no model is ever loaded.

  - the tracker: only the main step of a chat keeps it warm; another chat, a side call (title) or a sub-agent on the
    same model, an unload or an eviction make it cold
  - the precise countdown from /api/ps expires_at, "kept forever", Ollama unreachable
  - the request payloads sent to Ollama are unchanged by the tracking (prompt-cache contract)
  - the route: per-user access (another network user gets 404), setting off, never a request to a model
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from engine.llm.residency import warm_state
from engine.llm.residency.warm_state import WarmTracker, chat_state

NOW = datetime(2026, 10, 9, 12, 0, 0, tzinfo=timezone.utc)


def expiry(seconds: float) -> str:
    """An Ollama-style expires_at (nanoseconds, local offset) `seconds` after NOW."""
    moment = (NOW + timedelta(seconds=seconds)).astimezone(timezone(timedelta(hours=2)))
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond:06d}123+02:00"


class FakeOllama:
    """Only what chat_state reads: the tracker and /api/ps (a list, or an exception)."""

    def __init__(self, running=None, error: Exception | None = None):
        self.warm = WarmTracker()
        self.running = running or []
        self.error = error
        self.ps_calls = 0

    async def loaded_models(self, max_age: float = 2.0):
        self.ps_calls += 1
        if self.error:
            raise self.error
        return [dict(m) for m in self.running]


def record(tracker: WarmTracker, model: str, conversation: str | None, main: bool, prompt: int = 0, window: int = 0):
    """A request as OllamaClient records it, from the context of a turn of `conversation`."""
    async def inner():
        warm_state.bind_conversation(conversation)
        token = warm_state.enter_main_call() if main else None
        try:
            return tracker.started(model, prompt_tokens=prompt, window=window)
        finally:
            warm_state.exit_main_call(token)
    return asyncio.run(inner())


def state(ollama, conversation="c1", model="main:7b", **kwargs):
    return asyncio.run(chat_state(ollama, conversation, model, now=NOW.timestamp(), **kwargs))


# --------------------------------------------------------------------------- #
# Tracker and state
# --------------------------------------------------------------------------- #

def test_warm_only_after_the_chats_own_main_step_and_precise_countdown():
    ollama = FakeOllama([{"name": "main:7b", "model": "main:7b", "expires_at": expiry(24 * 60 + 30)}])
    assert state(ollama)["warm"] is False and state(ollama)["reason"] == "unknown"     # never ran here
    final = {"done": True, "eval_count": 200}
    WarmTracker.finished(record(ollama.warm, "main:7b", "c1", True, prompt=9600, window=16384), final)
    result = state(ollama)
    assert result["warm"] is True and result["reason"] == ""
    assert result["loaded"] is True and result["seconds_left"] == pytest.approx(24 * 60 + 30, abs=0.2)
    assert result["context"] == {"used": 9800, "window": 16384} and result["reload_tokens"] == 9800

    # A side call of the same chat (title, summary) on the same model replaces the cache: cold
    record(ollama.warm, "main:7b", "c1", False)
    assert state(ollama)["warm"] is False and state(ollama)["reason"] == "other"
    record(ollama.warm, "main:7b", "c1", True, prompt=9700, window=16384)
    assert state(ollama)["warm"] is True
    # Another chat on the same model: c1 cold (re-reads ~its last prompt), c2 warm
    record(ollama.warm, "main:7b", "c2", True, prompt=100, window=8192)
    cold = state(ollama)
    assert cold["warm"] is False and cold["reason"] == "other" and cold["reload_tokens"] == 9700
    assert state(ollama, "c2")["warm"] is True
    # A request outside any chat (an editor completion, a warm-up) on that model: c2 cold too
    record(ollama.warm, "main:7b", None, True)
    assert state(ollama, "c2")["warm"] is False
    # A request to ANOTHER model leaves the chat's model cache alone
    record(ollama.warm, "main:7b", "c2", True, prompt=120, window=8192)
    record(ollama.warm, "embed-model", "c2", False)
    assert state(ollama, "c2")["warm"] is True


def test_unloaded_evicted_kept_forever_and_unreachable():
    ollama = FakeOllama([])
    record(ollama.warm, "main:7b", "c1", True, prompt=500, window=4096)
    gone = state(ollama)                                   # evicted / expired: not in /api/ps
    assert gone["loaded"] is False and gone["warm"] is False and gone["reason"] == "unloaded"
    assert gone["seconds_left"] is None and gone["model"] == "main:7b"

    ollama.running = [{"name": "main:7b", "expires_at": expiry(400 * 24 * 3600)}]   # keep_alive -1
    kept = state(ollama)
    assert kept["kept"] is True and kept["seconds_left"] is None and kept["warm"] is True

    ollama.running = [{"name": "main:7b", "expires_at": expiry(-5)}]                # expiry just passed
    assert state(ollama)["seconds_left"] == 0.0

    ollama.warm.forget_model("main:7b")                   # CarlEgid unloaded it: the cache is gone
    assert state(ollama)["warm"] is False

    down = FakeOllama(error=httpx.ConnectError("refused"))
    record(down.warm, "main:7b", "c1", True, prompt=10, window=2048)
    unknown = state(down)
    assert unknown["loaded"] is None and unknown["warm"] is False and unknown["reason"] == "unknown"


def test_model_of_the_chat_and_tag_matching():
    ollama = FakeOllama([{"name": "llama3:latest", "model": "llama3:latest", "expires_at": expiry(60)}])
    # Without a main step known here, the given model is used ("llama3" == "llama3:latest")
    result = state(ollama, model="llama3", estimated_tokens=1234)
    assert result["model"] == "llama3" and result["loaded"] is True and result["reload_tokens"] == 1234
    assert result["context"] is None
    # The model of the chat's last main step wins (Auto chose another model)
    record(ollama.warm, "llama3:latest", "c1", True, prompt=50, window=2048)
    assert state(ollama, model="other:1b")["model"] == "llama3:latest"
    # Nothing known at all: /api/ps is not even asked
    empty = FakeOllama()
    assert asyncio.run(chat_state(empty, "c9", None))["model"] is None and empty.ps_calls == 0


def test_conversations_remembered_are_bounded():
    tracker = WarmTracker(max_conversations=3)
    for index in range(5):
        record(tracker, "m", f"c{index}", True, prompt=1, window=1)
    assert [tracker.last_main(f"c{i}") is not None for i in range(5)] == [False, False, True, True, True]


# --------------------------------------------------------------------------- #
# OllamaClient: the tracking with a mocked server, payloads unchanged
# --------------------------------------------------------------------------- #

def mocked_client(monkeypatch, bodies: list):
    from engine.llm.backends import ollama_client as module

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        bodies.append((request.url.path, json.loads(request.content or b"{}")))
        if request.url.path == "/api/chat" and json.loads(request.content).get("stream"):
            lines = [{"message": {"content": "ok"}}, {"done": True, "eval_count": 7, "prompt_eval_count": 30}]
            return httpx.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={"message": {"role": "assistant", "content": "t"}, "eval_count": 3})
        return httpx.Response(200, json={"response": "x"})

    real = httpx.AsyncClient
    monkeypatch.setattr(module.httpx, "AsyncClient", lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **k))
    return module.OllamaClient("http://ollama.test", keep_alive="30m")


def test_client_records_requests_and_sends_identical_payloads(monkeypatch):
    bodies: list = []
    client = mocked_client(monkeypatch, bodies)
    messages = [{"role": "system", "content": "stable"}, {"role": "user", "content": "hello there"}]

    async def scenario(main: bool):
        warm_state.bind_conversation("c1")
        token = warm_state.enter_main_call() if main else None
        try:
            async for _ in client.chat_stream("main:7b", messages, options={"num_ctx": 4096}):
                pass
        finally:
            warm_state.exit_main_call(token)
        await client.aclose()

    asyncio.run(scenario(main=True))
    owner = client.warm.owner("main:7b")
    assert owner.conversation == "c1" and owner.main and owner.window == 4096
    assert owner.prompt_tokens > 0 and owner.output_tokens == 7
    assert client.warm.is_warm("c1", "main:7b")
    asyncio.run(scenario(main=False))                     # the same request outside the main step
    assert not client.warm.is_warm("c1", "main:7b") and client.warm.last_main("c1") is owner
    # Tracking changes nothing in what Ollama receives
    assert bodies[0] == bodies[1]
    assert set(bodies[0][1]) == {"model", "messages", "stream", "keep_alive", "options"}

    async def side_calls():
        warm_state.bind_conversation("c1")
        await client.chat("main:7b", messages, options={"num_ctx": 4096})      # e.g. a title
        await client.aclose()
    client.warm.started("main:7b")                         # reset the owner
    record(client.warm, "main:7b", "c1", True)
    asyncio.run(side_calls())
    assert not client.warm.is_warm("c1", "main:7b")

    async def unload():
        await client.unload_model("main:7b")
        await client.aclose()
    record(client.warm, "main:7b", "c1", True)
    asyncio.run(unload())
    assert client.warm.owner("main:7b") is None


# --------------------------------------------------------------------------- #
# Route
# --------------------------------------------------------------------------- #

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)


@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as running:
        application.state.portal = running.portal
        yield application


def client_of(application, address):
    """A client on the running application's own event loop, as every request is outside the tests. A client that opens
    a loop of its own for each request now and then waited for ever for something the application's loop held."""
    client = TestClient(application, client=address)
    client.portal = application.state.portal
    return client


def register(client, username):
    response = client.post("/api/auth/register", json={"username": username, "password": "segreta123-test-passphrase"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_route_access_state_and_setting_off(app, monkeypatch):
    services = app.state.services
    ps_calls: list[int] = []

    async def loaded_models(max_age: float = 2.0):
        ps_calls.append(1)
        return [{"name": "main:7b", "model": "main:7b", "expires_at": expiry(10 * 3600 * 24 * 365)}]

    async def no_requests(*args, **kwargs):
        raise AssertionError("the memory clock must never send a request to a model")

    monkeypatch.setattr(services.ollama, "loaded_models", loaded_models)
    for name in ("chat", "chat_stream", "generate", "embed"):
        monkeypatch.setattr(services.ollama, name, no_requests)

    local, lan = client_of(app, LOCAL), client_of(app, LAN)
    owner = register(local, "padrone")
    member = register(lan, "ospite")
    chat = local.post("/api/conversations", json={"model": "main:7b"}, headers=owner).json()
    services.conversations.add_message(chat["id"], "user", "hello " * 50)

    response = local.get(f"/api/conversations/{chat['id']}/warm-state", headers=owner)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["enabled"] is True and body["busy"] is False and body["model"] == "main:7b"
    assert body["loaded"] is True and body["warm"] is False and body["reload_tokens"] > 0
    assert ps_calls
    # no request seen since the start: the context bar gets the conversation's estimate, never nothing
    window = services.settings.ollama.num_ctx
    assert body["context"] == {"used": body["reload_tokens"], "window": window} and window > 0

    record(services.ollama.warm, "main:7b", chat["id"], True, prompt=900, window=8192)
    body = local.get(f"/api/conversations/{chat['id']}/warm-state", headers=owner).json()
    assert body["warm"] is True and body["context"] == {"used": 900, "window": 8192}

    # Another network user never reaches this chat's state
    assert lan.get(f"/api/conversations/{chat['id']}/warm-state", headers=member).status_code == 404
    assert local.get("/api/conversations/not-an-id/warm-state", headers=owner).status_code == 404

    assert local.get("/api/config").json()["memory_clock"] is True
    monkeypatch.setattr(services.settings.interface, "memory_clock", False)
    monkeypatch.setattr("engine.api.routes.chat.conversations.chat_state", no_requests)     # off: Ollama is not even
    assert local.get(f"/api/conversations/{chat['id']}/warm-state", headers=owner).json() == {"enabled": False}  # asked


# --------------------------------------------------------------------------- #
# Multi-turn through ChatRunner: the real OllamaClient with a mocked server
# --------------------------------------------------------------------------- #

def test_chat_runner_turns_keep_the_last_chat_warm(services, monkeypatch):
    from types import SimpleNamespace

    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.llm.backends import ollama_client as module
    from engine.llm.catalogue.model_registry import ModelInfo

    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content or b"{}"))
        lines = [{"message": {"content": "Hello."}}, {"done": True, "eval_count": 4, "prompt_eval_count": 50}]
        return httpx.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())

    real = httpx.AsyncClient
    monkeypatch.setattr(module.httpx, "AsyncClient", lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **k))
    model = ModelInfo(name="m-test", capabilities=["tools"], context_length=8192)

    async def get_model(name):
        return model if name == "m-test" else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = nothing
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.ollama.embed = nothing
    ollama = services.ollama
    offline = ollama.loaded_models                         # the fixture's "nothing loaded" stub (no real server)

    async def loaded(max_age: float = 2.0):
        return [{"name": "m-test", "model": "m-test", "expires_at": expiry(1800)}]

    first = services.conversations.create_conversation()["id"]
    second = services.conversations.create_conversation()["id"]
    runner = ChatRunner(services)

    async def turn(cid, text):
        events = [json.loads(sse[6:]) async for sse in runner.stream_turn(ChatTurnRequest(
            conversation_id=cid, message=text, model="m-test", effort="fast", language="en"))]
        assert not [e for e in events if e["type"] == "error"], events
        ollama.loaded_models = loaded
        try:
            return {c: await chat_state(ollama, c, "m-test", now=NOW.timestamp()) for c in (first, second)}
        finally:
            ollama.loaded_models = offline

    async def scenario():
        return [await turn(first, "Hi"), await turn(first, "And again"), await turn(second, "Other chat"),
                await turn(first, "Back")]

    states = asyncio.run(scenario())
    assert [s[first]["warm"] for s in states] == [True, True, False, True]
    assert [s[second]["warm"] for s in states] == [False, False, True, False]
    assert states[2][first]["reason"] == "other" and states[2][first]["reload_tokens"] > 0
    assert states[1][first]["context"]["window"] == 8192
    assert states[1][first]["seconds_left"] == pytest.approx(1800, abs=1)
    # Tracking adds nothing to the requests
    assert sent and all(set(body) <= {"model", "messages", "stream", "keep_alive", "options", "tools", "think"}
                        for body in sent)


class FakeServer:
    def __init__(self, model: str, alive: bool = True, context: int = 16384):
        self.model, self.alive, self.context = model, alive, context


class FakeLlamaBackend:
    """Only what own_server_entry reads of the llamacpp backend."""

    def __init__(self, server, idle: float = 600, last_used: float = 0.0, active: int = 0, held: bool = False):
        self._server, self._active, self.held, self._last_used = server, active, held, last_used
        self._settings = type("S", (), {"idle_timeout_s": idle})()

    def served_name(self, model: str) -> str:
        return "inkling-2-mini" if model == "inkling-2-mini-base" else model


def test_a_model_on_carlegids_llama_server_is_loaded_with_its_idle_countdown():
    """/api/ps does not list CarlEgid's own llama-server: the clock asked only Ollama and always read "unloaded"."""
    ollama = FakeOllama(running=[])
    ollama.dispatch = FakeLlamaBackend(FakeServer("inkling-2-mini"), idle=600, last_used=NOW.timestamp() - 100)
    on = state(ollama, "c1", "inkling-2-mini-base")
    assert on["loaded"] is True and on["seconds_left"] == 500.0 and on["kept"] is False
    assert on["reason"] != "unloaded" and ollama.ps_calls == 0

    ollama.dispatch = FakeLlamaBackend(FakeServer("inkling-2-mini"), idle=600, last_used=NOW.timestamp() - 10, active=1)
    assert state(ollama, "c1", "inkling-2-mini-base")["seconds_left"] == 600.0      # in use: the timer restarts after
    ollama.dispatch = FakeLlamaBackend(FakeServer("inkling-2-mini"), idle=0)
    kept = state(ollama, "c1", "inkling-2-mini-base")
    assert kept["kept"] is True and kept["seconds_left"] is None

    # stopped, dead or serving another model: Ollama's /api/ps decides
    for server in (None, FakeServer("inkling-2-mini", alive=False), FakeServer("qwen3.6-35b-a3b")):
        ollama.dispatch = FakeLlamaBackend(server)
        assert state(ollama, "c1", "inkling-2-mini-base")["loaded"] is False
