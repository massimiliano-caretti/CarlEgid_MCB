"""
Pre-turn and post-turn pipeline of the chat runner, with a fake Ollama (httpx MockTransport):
  - the user text is embedded ONCE per turn (one request), shared by tools, memories, skills, documents;
  - the independent lookups run together (asyncio.gather);
  - the location never waits for the network;
  - the model title is written after "done" (the turn does not wait for it);
  - the conversation summary is not computed before the answer;
  - the coding initial analysis is skipped for short one-line requests.
"""

from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.llm.residency.memory_planner import GpuMemory
from engine.llm.catalogue.model_registry import ModelInfo

MODEL = "fake-main:7b"
USER_TEXT = "Please explain how the garden irrigation plan works for next week"


class FakeOllamaServer:
    """Answers the Ollama HTTP API; the title request can be held to prove it is not awaited by the turn."""

    def __init__(self):
        self.embed_inputs: list[list[str]] = []
        self.chat_requests: list[dict] = []
        self.release_title = asyncio.Event()
        self.title_started = asyncio.Event()

    async def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content or b"{}") if request.method == "POST" else {}
        if path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": MODEL, "size": 5 << 30, "size_vram": 5 << 30,
                                                          "context_length": 8192}]})
        if path == "/api/embed":
            self.embed_inputs.append(list(body["input"]))
            # The user text is orthogonal to every other text (tool descriptions): no semantic extra is chosen by a
            # tie between identical directions, so the prompt does not depend on the order of the tool registry
            return httpx.Response(200, json={"embeddings": [[1.0] + [0.0] * 7 if USER_TEXT in text else [0.0, 1.0] + [0.0] * 6
                                                            for text in body["input"]]})
        if path == "/api/chat":
            self.chat_requests.append({**body, "at": time.monotonic()})
            if body.get("stream"):
                lines = [{"message": {"content": "Here is the plan."}, "done": False},
                         {"message": {"content": ""}, "done": True, "prompt_eval_count": 10, "eval_count": 5}]
                return httpx.Response(200, content="\n".join(json.dumps(line) for line in lines).encode())
            prompt = body["messages"][0]["content"] if body["messages"] else ""
            if "very short title" in prompt:
                self.title_started.set()
                await self.release_title.wait()
                return httpx.Response(200, json={"message": {"content": "Garden irrigation plan"}})
            return httpx.Response(200, json={"message": {"content": '{"memories": []}'}})
        return httpx.Response(200, json={})

    def request_embeddings(self) -> list[list[str]]:
        """Embedding requests that contain the user text (the tool descriptions are a different job)."""
        return [inputs for inputs in self.embed_inputs if any(USER_TEXT in text for text in inputs)]


def install(services, server: FakeOllamaServer, monkeypatch):
    loop = asyncio.get_running_loop()
    services.ollama._http = httpx.AsyncClient(transport=httpx.MockTransport(server.handler))
    services.ollama._http_loop = loop
    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192, size_bytes=5 << 30)
    services.models._cache = {MODEL: model}
    services.models._last_refresh = time.monotonic()

    async def gpu():
        return GpuMemory(24 * 1024, 6 * 1024, 18 * 1024, True)

    monkeypatch.setattr("engine.llm.residency.memory_planner.planner.query_gpu_memory", gpu)
    services.residency._gpu_probe = gpu
    services.settings.memory.auto_extract = False
    services.recall = None
    services.settings.ollama.title_model = MODEL


def request(conversation_id=None, **extra) -> ChatTurnRequest:
    return ChatTurnRequest(conversation_id=conversation_id, message=USER_TEXT, model=MODEL, language="en", **extra)


async def drain(stream) -> list[dict]:
    return [json.loads(sse[6:]) async for sse in stream]


@pytest.mark.asyncio
async def test_one_embedding_per_turn_and_title_after_done(services, monkeypatch):
    server = FakeOllamaServer()
    install(services, server, monkeypatch)
    runner = ChatRunner(services)
    await services.tool_selector.warm_up()            # tool descriptions embedded beforehand (start-up)

    events = await asyncio.wait_for(drain(runner.stream_turn(request())), 20)
    assert events[-1]["type"] == "done"
    # The model title had not been written when the turn ended: the stream did not wait for it
    assert not server.release_title.is_set()
    provisional = [e for e in events if e["type"] == "title"]
    assert provisional and provisional[0]["provisional"] is True
    conversation_id = events[0]["conversation"]["id"]
    assert services.conversations.get_conversation(conversation_id)["title"] == provisional[0]["title"]

    await asyncio.wait_for(server.title_started.wait(), 5)
    server.release_title.set()
    await asyncio.wait_for(asyncio.gather(*runner._background), 5)
    assert services.conversations.get_conversation(conversation_id)["title"] == "Garden irrigation plan"

    # One single embedding request for the user text, shared by every lookup of the turn
    assert len(server.request_embeddings()) == 1
    assert services.ollama.embedding_cache.hits >= 2          # tool selection + memories found it in the cache


@pytest.mark.asyncio
async def test_renamed_chat_keeps_the_users_title(services, monkeypatch):
    server = FakeOllamaServer()
    install(services, server, monkeypatch)
    runner = ChatRunner(services)
    events = await asyncio.wait_for(drain(runner.stream_turn(request())), 20)
    conversation_id = events[0]["conversation"]["id"]
    services.conversations.update_conversation(conversation_id, title="My own name")
    server.release_title.set()
    await asyncio.wait_for(asyncio.gather(*runner._background), 5)
    assert services.conversations.get_conversation(conversation_id)["title"] == "My own name"


@pytest.mark.asyncio
async def test_lookups_run_together(services, monkeypatch):
    server = FakeOllamaServer()
    install(services, server, monkeypatch)
    server.release_title.set()
    both_started = asyncio.Event()
    started = set()

    def wrap(name, original):
        async def wrapper(*args, **kwargs):
            started.add(name)
            if len(started) == 2:
                both_started.set()
            await asyncio.wait_for(both_started.wait(), 3)       # a sequential pipeline would time out here
            return await original(*args, **kwargs)
        return wrapper

    services.tool_selector.select = wrap("tools", services.tool_selector.select)
    services.long_term_memory.search = wrap("memories", services.long_term_memory.search)
    runner = ChatRunner(services)
    events = await asyncio.wait_for(drain(runner.stream_turn(request())), 20)
    assert not [e for e in events if e["type"] == "error"], events
    assert started == {"tools", "memories"}
    await asyncio.wait_for(asyncio.gather(*runner._background), 5)


@pytest.mark.asyncio
async def test_location_never_waits_for_the_network(services, monkeypatch):
    from engine.core.awareness import location_awareness

    calls = []

    async def slow_collect(include_wifi=True):
        calls.append(include_wifi)
        await asyncio.sleep(5)
        return location_awareness.LocationReport(city="Rome", country="Italy", city_agreement=True)

    monkeypatch.setattr(location_awareness, "collect_location", slow_collect)
    awareness = location_awareness.LocationAwareness()
    report = await asyncio.wait_for(awareness.current(), 0.5)       # immediate, even with nothing cached
    assert report.short() == "unknown"
    await asyncio.sleep(0)
    assert calls == [False]                                         # refresh started in the background
    await asyncio.wait_for(awareness.current(), 0.5)
    assert calls == [False]                                         # only one refresh at a time
    awareness._refresh_task.cancel()


@pytest.mark.asyncio
async def test_summary_is_not_computed_before_the_answer(services, monkeypatch):
    server = FakeOllamaServer()
    install(services, server, monkeypatch)
    server.release_title.set()
    conversation = services.conversations.create_conversation(model=MODEL)
    for index in range(30):                        # a long chat: most of it is outside a small window
        services.conversations.add_message(conversation["id"], "user", f"Question {index}: " + "words " * 300)
        services.conversations.add_message(conversation["id"], "assistant", f"Answer {index}: " + "text " * 300, model=MODEL)
    summaries: list[float] = []
    release = asyncio.Event()

    async def slow_summarize(previous, messages, model=None, options=None):
        summaries.append(time.monotonic())
        await release.wait()
        return "summary of the old part"

    services.short_term_memory._summarize = slow_summarize

    async def small_context(*args, **kwargs):
        return {"num_ctx": 8192}

    services.memory_planner.options_for = small_context
    runner = ChatRunner(services)
    events = await asyncio.wait_for(drain(runner.stream_turn(request(conversation_id=conversation["id"]))), 20)
    assert events[-1]["type"] == "done"
    assert not [e for e in events if e["type"] == "error"], events
    answer_at = max(r["at"] for r in server.chat_requests if r.get("stream"))
    assert all(at > answer_at for at in summaries)           # never before the answer
    await asyncio.sleep(0.3)
    assert summaries, "the summary is brought up to date after the turn"
    release.set()
    await asyncio.wait_for(asyncio.gather(*runner._background), 5)
    assert services.short_term_memory.get_summary(conversation["id"])[0] == "summary of the old part"


def test_initial_analysis_threshold():
    from engine.agents.loop.agent_loop import analysis_worthwhile

    assert not analysis_worthwhile("rename foo to bar in utils.py", 20)
    assert analysis_worthwhile("rename foo to bar in utils.py", 0)               # 0 = always analyse
    assert analysis_worthwhile("Fix the bug.\nThe test test_api fails with a KeyError", 20)
    # a sentence wrapped onto the next line is one line (P2-10, 3b: the micro task m03 paid a full analysis call)
    assert not analysis_worthwhile("tests/test_due.py::test_due_on_sunday fallisce. Il test è giusto: correggi "
                                   "billing/due.py senza\nmodificare i test.", 20)
    assert analysis_worthwhile("fix this:\n```python\nx = 1\n```", 20)
    assert analysis_worthwhile(" ".join(["word"] * 25), 20)


def test_new_settings_have_safe_defaults(isolated_settings):
    assert isolated_settings.residency.enabled is True
    assert isolated_settings.residency.idle_seconds > 0
    assert isolated_settings.agent.initial_analysis_min_words >= 0
    assert isolated_settings.ollama.keep_alive


@pytest.mark.asyncio
async def test_embed_sends_keep_alive_and_caches_queries(services):
    sent = []

    async def handler(request):
        body = json.loads(request.content)
        sent.append(body)
        return httpx.Response(200, json={"embeddings": [[1.0, 0.0]] * len(body["input"])})

    services.ollama._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    services.ollama._http_loop = asyncio.get_running_loop()
    await services.ollama.embed("embedder", ["hello"])
    await services.ollama.embed("embedder", ["hello"])
    assert len(sent) == 1 and sent[0]["keep_alive"] == services.settings.ollama.keep_alive


@pytest.mark.asyncio
async def test_tool_embeddings_are_persisted(services, tmp_path):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    batches = []

    class Client:
        async def embed(self, model, texts):
            batches.append(len(texts))
            return [[float(len(t) % 7 + 1), 1.0] for t in texts]

    path = tmp_path / "tool_embeddings.npz"
    first = ToolSelector(services.tools, Client(), "embedder", cache_path=path)
    await first.warm_up()
    assert batches and path.exists()
    computed = sum(batches)
    second = ToolSelector(services.tools, Client(), "embedder", cache_path=path)
    await second.warm_up()
    assert sum(batches) == computed                        # loaded from disk: nothing embedded again
