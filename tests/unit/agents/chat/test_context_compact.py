"""
"/compact" (on-demand compaction, engine/agents/chat/compaction.py + ShortTermMemory.compact):
  - the chat's main model summarises the conversation up to its last request; the summary is saved with the
    compaction point and the window of the next turns starts at that request (summary in the system prompt);
  - the stored messages are never changed or deleted;
  - an empty summary saves nothing and says so (the plain trim stays as it is);
  - the route is for the owner of the chat only and waits for a running answer;
  - without a compaction the window is exactly as before (no floor argument).
No real model is loaded: Ollama is a fake.
"""

from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.chat.compaction import compact_chat, main_model
from engine.llm.context import context_builder as cb
from engine.llm.context.context_builder import ContextBuilder, WindowState, plan_window, reset_token_calibration
from engine.llm.residency.memory_planner import GpuMemory
from engine.llm.catalogue.model_registry import ModelInfo
from engine.memory.short_term_memory import CompactionFailed, ShortTermMemory

MODEL = "fake-main:7b"
SUMMARY = "- The user asked many numbered questions; each got an answer."


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture(autouse=True)
def clean_calibration():
    reset_token_calibration()
    yield
    reset_token_calibration()


def words(tokens: int) -> str:
    return "word " * int(tokens * cb.CHARS_PER_TOKEN / 5)


class SummaryClient:
    """chat() answers the summary requests with `reply` and records the model used."""

    def __init__(self, reply: str = SUMMARY):
        self.reply, self.calls = reply, []

    async def chat(self, model, messages, think=None, options=None, **_):
        self.calls.append((model, messages[0]["content"]))
        return {"role": "assistant", "content": self.reply}

    async def context_for(self, model, options=None):
        return 16384


def make_chat(services, pairs: int = 6) -> str:
    conversation = services.conversations.create_conversation(model=MODEL)
    for index in range(pairs):
        services.conversations.add_message(conversation["id"], "user", f"Question {index}")
        services.conversations.add_message(conversation["id"], "assistant", f"Answer {index}", model=MODEL)
    return conversation["id"]


# --------------------------------------------------------------------------- #
# ShortTermMemory.compact
# --------------------------------------------------------------------------- #

def test_compact_summarises_up_to_the_last_request_and_keeps_every_message(services):
    conversation_id = make_chat(services)
    client = SummaryClient()
    memory = ShortTermMemory(services.database, client, "small-summary:1b")
    history = services.conversations.list_messages(conversation_id)
    summary, folded = run(memory.compact(conversation_id, history, MODEL))
    assert summary == SUMMARY and folded == 10                    # 5 earlier exchanges; the last request stays
    assert client.calls and client.calls[0][0] == MODEL           # the chat's main model, not the summary model
    assert "Question 4" in client.calls[0][1] and "Question 5" not in client.calls[0][1]
    last_request = [m for m in history if m["role"] == "user"][-1]
    assert memory.compact_floor(conversation_id) == last_request["seq"]
    assert memory.get_summary(conversation_id) == (SUMMARY, history[-3]["seq"])
    assert services.conversations.list_messages(conversation_id) == history          # nothing edited or deleted
    # The floor survives a restart (read from the database) and goes with a reset of the summary
    assert ShortTermMemory(services.database, client, "x").compact_floor(conversation_id) == last_request["seq"]
    # Nothing new to fold: no second call
    assert run(memory.compact(conversation_id, history, MODEL)) == ("", 0) and len(client.calls) == 1
    memory.reset(conversation_id)
    assert memory.compact_floor(conversation_id) == 0


def test_an_empty_summary_saves_nothing(services):
    conversation_id = make_chat(services)
    memory = ShortTermMemory(services.database, SummaryClient(reply="  "), "x")
    with pytest.raises(CompactionFailed):
        run(memory.compact(conversation_id, services.conversations.list_messages(conversation_id), MODEL))
    assert memory.get_summary(conversation_id) == ("", 0) and memory.compact_floor(conversation_id) == 0


def test_compact_chat_reports_success_and_fallback(services):
    conversation_id = make_chat(services)
    conversation = services.conversations.get_conversation(conversation_id)
    services.models._cache = {MODEL: ModelInfo(name=MODEL)}
    services.models._last_refresh = time.monotonic()
    services.short_term_memory._client = SummaryClient(reply="")
    failed = run(compact_chat(services, conversation))
    assert failed["compacted"] is False and failed["fallback"] is True
    assert failed["message"].key.startswith("The summary could not be written")
    services.short_term_memory._client = SummaryClient()
    done = run(compact_chat(services, conversation))
    assert done["compacted"] is True and done["summary"] == SUMMARY and done["folded"] == 10 and done["model"] == MODEL
    again = run(compact_chat(services, conversation))
    assert again["compacted"] is False and again["fallback"] is False and again["summary"] == SUMMARY


def test_main_model_follows_the_chat(services):
    services.models._cache = {MODEL: ModelInfo(name=MODEL)}
    services.models._last_refresh = time.monotonic()
    history = [{"role": "assistant", "model": MODEL}]
    assert run(main_model(services, {"model": MODEL}, [])) == MODEL
    assert run(main_model(services, {"model": "auto"}, history)) == MODEL                 # Auto: the last answer's
    assert run(main_model(services, {"model": "gone:1b"}, [])) == services.settings.ollama.default_model


# --------------------------------------------------------------------------- #
# The window: floor applied, and nothing changes without one
# --------------------------------------------------------------------------- #

def pairs(count: int) -> list[tuple[dict, dict]]:
    out = []
    for seq in range(1, count + 1):
        role = "user" if seq % 2 else "assistant"
        stored = {"seq": seq, "role": role, "content": f"m{seq}"}
        out.append((stored, {"role": role, "content": f"m{seq}"}))
    return out


def test_the_window_starts_at_the_compaction_point():
    builder = ContextBuilder(16384)
    model = ModelInfo(name=MODEL, context_length=16384)
    history = [stored for stored, _ in pairs(10)]
    plain = run(builder.convert_and_split(history, model, 10_000, state_key="a"))
    assert len(plain.kept) == 10 and plain.dropped_stored == []
    floored = run(builder.convert_and_split(history, model, 10_000, state_key="b", cut_floor=9))
    assert [m["content"] for m in floored.kept] == ["m9", "m10"]
    assert [m["seq"] for m in floored.dropped_stored] == list(range(1, 9))
    # The same as a window planned without the floor argument at all (no floor = byte-identical)
    state = WindowState()
    assert [m for _, m in plan_window(pairs(10), 10_000, state)] == plain.kept


# --------------------------------------------------------------------------- #
# Route
# --------------------------------------------------------------------------- #

@pytest.fixture()
def api(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.app_ref = app
        yield client


def test_compact_route(api, monkeypatch):
    services = api.app_ref.state.services
    services.models._cache = {MODEL: ModelInfo(name=MODEL)}
    services.models._last_refresh = time.monotonic()
    services.short_term_memory._client = SummaryClient()
    conversation_id = make_chat(services)
    answer = api.post(f"/api/conversations/{conversation_id}/compact")
    assert answer.status_code == 200
    body = answer.json()
    assert body["compacted"] is True and body["summary"] == SUMMARY
    assert body["message_key"].startswith("Conversation compacted: {count}") and body["message_params"] == {"count": 10}
    summary = api.get(f"/api/conversations/{conversation_id}/summary").json()
    assert summary["summary"] == SUMMARY and summary["compacted_seq"] > 0
    # Another user's chat is not found; a running answer makes it wait
    other = services.conversations.create_conversation(model=MODEL, user_id="someone-else")
    assert api.post(f"/api/conversations/{other['id']}/compact").status_code == 404
    assert api.get(f"/api/conversations/{other['id']}/summary").status_code == 404
    monkeypatch.setattr(api.app_ref.state.chat_runner, "is_busy", lambda _id: True)
    assert api.post(f"/api/conversations/{conversation_id}/compact").status_code == 409
    assert "compact" in api.get("/api/editor/capabilities").json()["features"]


# --------------------------------------------------------------------------- #
# Multi-turn: the next turn starts from the summary
# --------------------------------------------------------------------------- #

class FakeOllamaServer:
    def __init__(self, summary: str = SUMMARY):
        self.summary, self.chat_requests = summary, []

    async def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content or b"{}") if request.method == "POST" else {}
        if path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": MODEL, "size": 5 << 30, "size_vram": 5 << 30,
                                                          "context_length": 32768}]})
        if path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[0.1 * (i + 1)] * 8 for i in range(len(body["input"]))]})
        if path == "/api/chat":
            self.chat_requests.append(body)
            if body.get("stream"):
                lines = [{"message": {"content": "Done."}, "done": False},
                         {"message": {"content": ""}, "done": True, "prompt_eval_count": 10, "eval_count": 5}]
                return httpx.Response(200, content="\n".join(json.dumps(line) for line in lines).encode())
            prompt = body["messages"][0]["content"] if body["messages"] else ""
            reply = self.summary if "Update the SUMMARY" in prompt else "Short title"
            return httpx.Response(200, json={"message": {"content": reply}})
        return httpx.Response(200, json={})

    def main_requests(self) -> list[dict]:
        return [r for r in self.chat_requests if r.get("stream")]


def install(services, server, monkeypatch):
    services.ollama._http = httpx.AsyncClient(transport=httpx.MockTransport(server.handler))
    services.ollama._http_loop = asyncio.get_running_loop()
    services.models._cache = {MODEL: ModelInfo(name=MODEL, capabilities=["tools"], context_length=32768,
                                               size_bytes=5 << 30)}
    services.models._last_refresh = time.monotonic()

    async def gpu():
        return GpuMemory(24 * 1024, 6 * 1024, 18 * 1024, True)

    monkeypatch.setattr("engine.llm.residency.memory_planner.planner.query_gpu_memory", gpu)
    services.residency._gpu_probe = gpu
    services.settings.memory.auto_extract = False
    services.recall = None
    services.settings.ollama.title_model = MODEL


async def drain(stream) -> list[dict]:
    return [json.loads(sse[6:]) async for sse in stream]


@pytest.mark.parametrize("summary", [SUMMARY, ""])
@pytest.mark.asyncio
async def test_turns_after_compact(services, monkeypatch, summary):
    server = FakeOllamaServer(summary)
    install(services, server, monkeypatch)
    runner = ChatRunner(services)
    conversation_id = make_chat(services, pairs=4)
    request = ChatTurnRequest(conversation_id=conversation_id, message="Question 4", model=MODEL, language="en")
    await asyncio.wait_for(drain(runner.stream_turn(request)), 30)
    await asyncio.wait_for(asyncio.gather(*runner._background), 20)
    before = [m["content"] for m in server.main_requests()[-1]["messages"][1:]]
    assert any("Question 0" in text for text in before)              # the whole short chat is in the window

    stored = services.conversations.list_messages(conversation_id)
    result = await compact_chat(services, services.conversations.get_conversation(conversation_id))
    assert services.conversations.list_messages(conversation_id) == stored        # never edited

    request = ChatTurnRequest(conversation_id=conversation_id, message="Question 5", model=MODEL, language="en")
    await asyncio.wait_for(drain(runner.stream_turn(request)), 30)
    await asyncio.wait_for(asyncio.gather(*runner._background), 20)
    last = server.main_requests()[-1]["messages"]
    window = " ".join(m["content"] for m in last[1:])
    if summary:
        assert result["compacted"] is True
        assert SUMMARY in last[0]["content"]                         # in the system prompt
        # The older exchanges left the window (the session index of the archive may still name them)
        assert not any(m["content"] in ("Answer 0", "Answer 3") for m in last[1:])
        assert "Question 4" in window and "Done." in window and "Question 5" in window   # the last exchange stays
    else:
        assert result["compacted"] is False and result["fallback"] is True
        assert "Question 0" in window                                # as before: nothing folded
