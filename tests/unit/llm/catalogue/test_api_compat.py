"""
Tests of the client-compatible APIs: Anthropic Messages (/v1/messages) and OpenAI Responses (/v1/responses),
plus the OpenAI chat route after the extraction of the shared helpers.
No real model is called: Ollama, the model list, the memory planner and the agent turn are fakes.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from engine.llm.catalogue.model_registry import ModelInfo

LOCAL_MODEL = "fake-coder:7b"


def parse_sse(text: str) -> list[tuple[str, dict]]:
    """(event name, payload) of a named-event SSE stream."""
    events = []
    for block in text.strip().split("\n\n"):
        name, data = "", None
        for line in block.splitlines():
            if line.startswith("event: "):
                name = line[len("event: "):]
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
        if data is not None:
            events.append((name, data))
    return events


class FakeOllama:
    """Scripted answers: each call pops the next list of chunks (native Ollama format) and records the request."""

    def __init__(self):
        self.scripts: list[list[dict]] = []
        self.calls: list[dict] = []

    async def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.calls.append({"model": model, "messages": messages, "tools": tools, "think": think, "options": options})
        for chunk in self.scripts.pop(0):
            yield chunk


def text_chunks(*pieces: str, thinking: str = "", calls: list[dict] | None = None, reason: str = "stop") -> list[dict]:
    chunks = []
    if thinking:
        chunks.append({"message": {"thinking": thinking}})
    chunks += [{"message": {"content": piece}} for piece in pieces]
    if calls:
        chunks.append({"message": {"tool_calls": [{"function": call} for call in calls]}})
    chunks.append({"done": True, "done_reason": reason, "prompt_eval_count": 42, "eval_count": 7, "message": {}})
    return chunks


@pytest.fixture()
def app_client(isolated_settings, monkeypatch):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        services = app.state.services
        fake = FakeOllama()
        model = ModelInfo(name=LOCAL_MODEL, capabilities=["completion", "tools", "thinking"], context_length=32768,
                          size_bytes=4_000_000_000)

        async def list_models():
            return [model]

        async def get(name):
            return model if name == LOCAL_MODEL else None

        async def options_for(model_info, requested_ctx, min_ctx=0):
            return {"num_ctx": max(8192, min_ctx)}

        monkeypatch.setattr(services.models, "list_models", list_models)
        monkeypatch.setattr(services.models, "get", get)
        monkeypatch.setattr(services.memory_planner, "options_for", options_for)
        monkeypatch.setattr(services.ollama, "chat_stream", fake.chat_stream)
        client.fake = fake
        client.app_ref = app
        yield client


def fake_agent(app, monkeypatch, pieces=("Hello ", "from CarlEgid"), seen=None):
    """Replaces the agent turn with scripted engine events; records the turn requests."""
    runner = app.state.chat_runner

    async def stream_turn(turn, detach_on_disconnect=True):
        if seen is not None:
            seen.append(turn)
        yield 'data: {"type": "tool_call", "name": "web_search", "call_id": "1", "arguments": {}}\n\n'
        yield 'data: {"type": "permission_request", "request_id": "perm1", "tool_name": "run_shell"}\n\n'
        for piece in pieces:
            yield f"data: {json.dumps({'type': 'token', 'text': piece})}\n\n"
        yield 'data: {"type": "done"}\n\n'

    denied = []
    monkeypatch.setattr(runner, "stream_turn", stream_turn)
    monkeypatch.setattr(app.state.services.permissions, "resolve", lambda request_id, decision: denied.append((request_id, decision)))
    return denied


# --------------------------------------------------------------------------- #
# Authentication (shared by every /v1 route)
# --------------------------------------------------------------------------- #

def set_api_key(app, key: str):
    app.state.services.settings.integrations.setdefault("openai_api", {})["api_key"] = key


def test_auth_bearer_and_x_api_key(app_client):
    app = app_client.app_ref
    set_api_key(app, "s3cret")
    try:
        body = {"model": LOCAL_MODEL, "max_tokens": 50, "messages": [{"role": "user", "content": "hi"}]}
        assert app_client.post("/v1/messages", json=body).status_code == 401
        refused = app_client.post("/v1/messages", json=body, headers={"x-api-key": "wrong"})
        assert refused.status_code == 401 and refused.json()["type"] == "error"
        assert refused.json()["error"]["type"] == "authentication_error"
        app_client.fake.scripts = [text_chunks("ok"), text_chunks("ok")]
        assert app_client.post("/v1/messages", json=body, headers={"x-api-key": "s3cret"}).status_code == 200
        assert app_client.post("/v1/messages", json=body, headers={"Authorization": "Bearer s3cret"}).status_code == 200
        # Responses and chat completions: Bearer only
        responses_body = {"model": LOCAL_MODEL, "input": "hi"}
        assert app_client.post("/v1/responses", json=responses_body, headers={"x-api-key": "s3cret"}).status_code == 401
        assert app_client.post("/v1/chat/completions", json={"model": "carlegid", "messages": []}).status_code == 401
        assert app_client.get("/v1/models", headers={"x-api-key": "s3cret"}).status_code == 200
    finally:
        set_api_key(app, "")


def test_requests_from_the_network_need_a_key(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.50", 50000)) as client:
        body = {"model": LOCAL_MODEL, "max_tokens": 10, "messages": [{"role": "user", "content": "hi"}]}
        assert client.post("/v1/messages", json=body).status_code == 401
        assert client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "hi"}).status_code == 401


def test_models_list_has_openai_and_anthropic_fields(app_client):
    data = app_client.get("/v1/models").json()
    ids = [m["id"] for m in data["data"]]
    assert ids[0] == "carlegid" and LOCAL_MODEL in ids
    first = data["data"][0]
    assert first["object"] == "model" and first["type"] == "model" and first["display_name"] == "carlegid"
    assert data["object"] == "list" and data["has_more"] is False and data["first_id"] == "carlegid"


# --------------------------------------------------------------------------- #
# Anthropic Messages
# --------------------------------------------------------------------------- #

def test_anthropic_non_streaming_with_tool_use(app_client):
    app_client.fake.scripts = [text_chunks("Let me look.", thinking="plan", calls=[{"name": "read", "arguments": {"path": "a.py"}}])]
    body = {
        "model": LOCAL_MODEL, "max_tokens": 300, "system": [{"type": "text", "text": "You are a coder"}],
        "thinking": {"type": "enabled", "budget_tokens": 1000},
        "tools": [{"name": "read", "description": "Read a file", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}}},
                  {"type": "web_search_20250305", "name": "web_search"}],
        "messages": [{"role": "user", "content": "open a.py"}],
    }
    answer = app_client.post("/v1/messages", json=body).json()
    assert answer["type"] == "message" and answer["role"] == "assistant" and answer["model"] == LOCAL_MODEL
    assert [b["type"] for b in answer["content"]] == ["thinking", "text", "tool_use"]
    tool_use = answer["content"][2]
    assert tool_use["name"] == "read" and tool_use["input"] == {"path": "a.py"} and tool_use["id"].startswith("toolu_")
    assert answer["stop_reason"] == "tool_use"
    assert answer["usage"] == {"input_tokens": 42, "output_tokens": 7, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
    call = app_client.fake.calls[-1]
    assert call["messages"][0] == {"role": "system", "content": "You are a coder"}
    assert [t["function"]["name"] for t in call["tools"]] == ["read"]          # server tools are skipped
    assert call["think"] is True and call["options"]["num_predict"] == 300


def test_anthropic_tool_round_trip_maps_tool_results(app_client):
    app_client.fake.scripts = [text_chunks("The file defines main().")]
    body = {
        "model": LOCAL_MODEL, "max_tokens": 200,
        "tools": [{"name": "read", "description": "Read", "input_schema": {"type": "object", "properties": {}}}],
        "messages": [
            {"role": "user", "content": "open a.py"},
            {"role": "assistant", "content": [{"type": "thinking", "thinking": "need file", "signature": "x"},
                                              {"type": "text", "text": "Reading."},
                                              {"type": "tool_use", "id": "toolu_1", "name": "read", "input": {"path": "a.py"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1",
                                          "content": [{"type": "text", "text": "def main(): pass"}]},
                                         {"type": "text", "text": "what is in it?"}]},
        ],
    }
    answer = app_client.post("/v1/messages", json=body).json()
    assert answer["stop_reason"] == "end_turn" and answer["content"] == [{"type": "text", "text": "The file defines main()."}]
    sent = app_client.fake.calls[-1]["messages"]
    assert sent[1] == {"role": "assistant", "content": "Reading.", "thinking": "need file",
                       "tool_calls": [{"function": {"name": "read", "arguments": {"path": "a.py"}}}]}
    assert sent[2] == {"role": "tool", "content": "def main(): pass", "tool_name": "read"}
    assert sent[3] == {"role": "user", "content": "what is in it?"}
    assert app_client.fake.calls[-1]["think"] is False             # thinking not requested


def test_anthropic_streaming_event_sequence(app_client):
    app_client.fake.scripts = [text_chunks("Hel", "lo", thinking="hmm", calls=[{"name": "read", "arguments": {"path": "b"}}])]
    body = {"model": LOCAL_MODEL, "max_tokens": 100, "stream": True,
            "tools": [{"name": "read", "input_schema": {"type": "object"}}],
            "messages": [{"role": "user", "content": "hi"}]}
    response = app_client.post("/v1/messages", json=body)
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(response.text)
    names = [name for name, _ in events]
    assert names == [
        "message_start",
        "content_block_start", "content_block_delta", "content_block_delta", "content_block_stop",       # thinking (+signature)
        "content_block_start", "content_block_delta", "content_block_delta", "content_block_stop",       # text
        "content_block_start", "content_block_delta", "content_block_stop",                              # tool_use
        "message_delta", "message_stop",
    ]
    assert all(payload["type"] == name for name, payload in events)
    assert events[1][1]["content_block"]["type"] == "thinking"
    assert events[3][1]["delta"]["type"] == "signature_delta"
    assert events[6][1]["delta"] == {"type": "text_delta", "text": "Hel"}
    tool_start = events[9][1]
    assert tool_start["index"] == 2 and tool_start["content_block"]["type"] == "tool_use"
    assert json.loads(events[10][1]["delta"]["partial_json"]) == {"path": "b"}
    delta = events[12][1]
    assert delta["delta"]["stop_reason"] == "tool_use"
    assert delta["usage"]["output_tokens"] == 7 and delta["usage"]["cache_read_input_tokens"] == 0
    assert events[0][1]["message"]["usage"]["cache_read_input_tokens"] == 0


def test_anthropic_max_tokens_stop_reason_and_unknown_model(app_client):
    app_client.fake.scripts = [text_chunks("cut", reason="length")]
    body = {"model": LOCAL_MODEL, "max_tokens": 5, "messages": [{"role": "user", "content": "long"}]}
    assert app_client.post("/v1/messages", json=body).json()["stop_reason"] == "max_tokens"
    missing = app_client.post("/v1/messages", json={**body, "model": "claude-sonnet-x"})
    assert missing.status_code == 404 and missing.json()["error"]["type"] == "not_found_error"


def test_anthropic_model_aliases(app_client):
    settings = app_client.app_ref.state.services.settings
    settings.integrations.setdefault("openai_api", {})["model_aliases"] = {"claude-*": LOCAL_MODEL}
    try:
        app_client.fake.scripts = [text_chunks("aliased")]
        body = {"model": "claude-haiku-4", "max_tokens": 20, "messages": [{"role": "user", "content": "hi"}]}
        answer = app_client.post("/v1/messages", json=body).json()
        assert answer["content"][0]["text"] == "aliased" and app_client.fake.calls[-1]["model"] == LOCAL_MODEL
    finally:
        settings.integrations["openai_api"].pop("model_aliases", None)


def test_anthropic_count_tokens(app_client):
    result = app_client.post("/v1/messages/count_tokens", json={"model": LOCAL_MODEL, "messages": [{"role": "user", "content": "x" * 350}]})
    assert result.status_code == 200 and result.json()["input_tokens"] >= 100


def test_anthropic_carlegid_agent_denies_permissions(app_client, monkeypatch):
    seen = []
    denied = fake_agent(app_client.app_ref, monkeypatch, seen=seen)
    body = {"model": "carlegid", "max_tokens": 100, "messages": [{"role": "user", "content": "find news"}],
            "thinking": {"type": "enabled", "budget_tokens": 500}}
    answer = app_client.post("/v1/messages", json=body).json()
    text = answer["content"][0]["text"]
    assert "web_search" in text and text.endswith("Hello from CarlEgid")
    assert denied == [("perm1", "deny")]
    assert seen[0].full_access is False and seen[0].effort == "deep"
    # streaming: text deltas then message_stop
    events = parse_sse(app_client.post("/v1/messages", json={**body, "stream": True}).text)
    assert events[0][0] == "message_start" and events[-1][0] == "message_stop"
    assert "".join(p["delta"]["text"] for n, p in events if n == "content_block_delta").endswith("Hello from CarlEgid")


def test_anthropic_carlegid_rejects_tool_result_as_last_message(app_client):
    body = {"model": "carlegid", "max_tokens": 10, "messages": [
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": "x"}]}]}
    answer = app_client.post("/v1/messages", json=body)
    assert answer.status_code == 400 and answer.json()["type"] == "error"


# --------------------------------------------------------------------------- #
# OpenAI Responses
# --------------------------------------------------------------------------- #

def test_responses_is_stateless(app_client):
    for field in ("previous_response_id", "conversation"):
        refused = app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "hi", field: "resp_123"})
        assert refused.status_code == 400 and refused.json()["error"]["param"] == field


def test_responses_non_streaming_function_call(app_client):
    app_client.fake.scripts = [text_chunks("Running it.", thinking="think", calls=[{"name": "shell", "arguments": {"cmd": ["ls"]}}])]
    body = {"model": LOCAL_MODEL, "instructions": "be brief", "reasoning": {"effort": "high"},
            "tools": [{"type": "function", "name": "shell", "parameters": {"type": "object", "properties": {"cmd": {"type": "array"}}}},
                      {"type": "web_search"}],
            "input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "list files"}]}]}
    answer = app_client.post("/v1/responses", json=body).json()
    assert answer["object"] == "response" and answer["status"] == "completed"
    assert [item["type"] for item in answer["output"]] == ["reasoning", "message", "function_call"]
    call = answer["output"][2]
    assert call["name"] == "shell" and json.loads(call["arguments"]) == {"cmd": ["ls"]} and call["call_id"].startswith("call_")
    assert answer["output"][1]["content"][0] == {"type": "output_text", "text": "Running it.", "annotations": []}
    assert answer["usage"]["input_tokens"] == 42 and answer["usage"]["output_tokens"] == 7
    sent = app_client.fake.calls[-1]
    assert sent["messages"][0] == {"role": "system", "content": "be brief"} and sent["think"] is True
    assert [t["function"]["name"] for t in sent["tools"]] == ["shell"]


def test_responses_tool_round_trip_input_items(app_client):
    app_client.fake.scripts = [text_chunks("Two files.")]
    body = {"model": LOCAL_MODEL, "reasoning": {"effort": "minimal"},
            "tools": [{"type": "function", "name": "shell", "parameters": {"type": "object"}},
                      {"type": "custom", "name": "apply_patch", "description": "patch"}],
            "input": [
                {"role": "developer", "content": "dev rules"},
                {"type": "message", "role": "user", "content": "list"},
                {"type": "reasoning", "summary": [{"type": "summary_text", "text": "use ls"}]},
                {"type": "function_call", "call_id": "c1", "name": "shell", "arguments": "{\"cmd\": [\"ls\"]}"},
                {"type": "function_call_output", "call_id": "c1", "output": "a.py\nb.py"},
                {"type": "custom_tool_call", "call_id": "c2", "name": "apply_patch", "input": "*** Begin Patch"},
                {"type": "custom_tool_call_output", "call_id": "c2", "output": "done"},
                {"type": "message", "role": "user", "content": "how many?"},
            ]}
    answer = app_client.post("/v1/responses", json=body).json()
    assert answer["output"][-1]["content"][0]["text"] == "Two files."
    sent = app_client.fake.calls[-1]
    messages = sent["messages"]
    assert messages[0] == {"role": "system", "content": "dev rules"}
    assert messages[2] == {"role": "assistant", "content": "", "thinking": "use ls",
                           "tool_calls": [{"function": {"name": "shell", "arguments": {"cmd": ["ls"]}}}]}
    assert messages[3] == {"role": "tool", "content": "a.py\nb.py", "tool_name": "shell"}
    assert messages[4]["tool_calls"][0]["function"] == {"name": "apply_patch", "arguments": {"input": "*** Begin Patch"}}
    assert messages[5] == {"role": "tool", "content": "done", "tool_name": "apply_patch"}
    assert messages[6] == {"role": "user", "content": "how many?"}
    assert sent["think"] is False
    custom = next(t for t in sent["tools"] if t["function"]["name"] == "apply_patch")
    assert custom["function"]["parameters"]["required"] == ["input"]


def test_responses_streaming_event_sequence(app_client):
    app_client.fake.scripts = [text_chunks("Hi", " there", thinking="r", calls=[{"name": "shell", "arguments": {"cmd": "ls"}}])]
    body = {"model": LOCAL_MODEL, "stream": True, "tools": [{"type": "function", "name": "shell", "parameters": {}}], "input": "hello"}
    events = parse_sse(app_client.post("/v1/responses", json=body).text)
    names = [name for name, _ in events]
    assert names == [
        "response.created", "response.in_progress",
        "response.output_item.added", "response.reasoning_summary_part.added", "response.reasoning_summary_text.delta",
        "response.reasoning_summary_text.done", "response.reasoning_summary_part.done", "response.output_item.done",
        "response.output_item.added", "response.content_part.added", "response.output_text.delta", "response.output_text.delta",
        "response.output_text.done", "response.content_part.done", "response.output_item.done",
        "response.output_item.added", "response.function_call_arguments.delta", "response.function_call_arguments.done",
        "response.output_item.done",
        "response.completed",
    ]
    assert [payload["sequence_number"] for _, payload in events] == list(range(len(events)))
    assert all(payload["type"] == name for name, payload in events)
    assert events[12][1]["text"] == "Hi there"
    assert json.loads(events[17][1]["arguments"]) == {"cmd": "ls"}
    completed = events[-1][1]["response"]
    assert completed["status"] == "completed" and [i["type"] for i in completed["output"]] == ["reasoning", "message", "function_call"]
    assert completed["usage"]["total_tokens"] == 49


def test_responses_custom_tool_call_output(app_client):
    app_client.fake.scripts = [text_chunks(calls=[{"name": "apply_patch", "arguments": {"input": "*** Begin Patch\n*** End Patch"}}])]
    body = {"model": LOCAL_MODEL, "stream": True, "tools": [{"type": "custom", "name": "apply_patch"}], "input": "patch it"}
    events = parse_sse(app_client.post("/v1/responses", json=body).text)
    names = [name for name, _ in events]
    assert "response.custom_tool_call_input.done" in names
    item = events[-1][1]["response"]["output"][0]
    assert item["type"] == "custom_tool_call" and item["input"].startswith("*** Begin Patch")


def test_responses_carlegid_agent(app_client, monkeypatch):
    seen = []
    denied = fake_agent(app_client.app_ref, monkeypatch, pieces=("All ", "done"), seen=seen)
    body = {"model": "carlegid", "input": [{"type": "message", "role": "user", "content": "do it"}], "reasoning": {"effort": "low"}}
    answer = app_client.post("/v1/responses", json=body).json()
    assert answer["output"][0]["type"] == "message" and answer["output"][0]["content"][0]["text"].endswith("All done")
    assert denied == [("perm1", "deny")] and seen[0].effort == "fast"
    events = parse_sse(app_client.post("/v1/responses", json={**body, "stream": True},
                                       headers={"x-carlegid-effort": "heavy"}).text)
    assert events[0][0] == "response.created" and events[-1][0] == "response.completed"
    assert seen[-1].effort == "heavy"


# --------------------------------------------------------------------------- #
# OpenAI chat completions: unchanged behaviour after the extraction of the helpers
# --------------------------------------------------------------------------- #

def test_openai_chat_completions_agent_still_works(app_client, monkeypatch):
    from engine.api.compat import openai as routes_openai_compat

    assert routes_openai_compat.message_text({"content": [{"type": "text", "text": "a"}]}) == "a"
    assert callable(routes_openai_compat.prepare_conversation) and routes_openai_compat.AGENT_MODEL_ID == "carlegid"
    denied = fake_agent(app_client.app_ref, monkeypatch)
    body = {"model": "carlegid", "messages": [{"role": "system", "content": "rules"}, {"role": "user", "content": "hi"}]}
    answer = app_client.post("/v1/chat/completions", json=body).json()
    assert answer["object"] == "chat.completion" and answer["choices"][0]["message"]["content"].endswith("Hello from CarlEgid")
    assert denied == [("perm1", "deny")]
    stream = app_client.post("/v1/chat/completions", json={**body, "stream": True}).text
    assert stream.rstrip().endswith("data: [DONE]")
    assert app_client.post("/v1/chat/completions", json={"model": "carlegid", "messages": [{"role": "assistant", "content": "x"}]}).status_code == 400
