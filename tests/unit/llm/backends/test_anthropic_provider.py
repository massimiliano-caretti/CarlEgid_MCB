"""
UNS-27: the panel's provider connections (engine/llm/backends/openai_compatible/providers.py, anthropic_wire.py)
against fake servers behind an httpx MockTransport (no network):

  - OFF by default: no endpoint, no backend, the model list unchanged;
  - Anthropic's Messages API: x-api-key + anthropic-version, POST /messages, the system apart, tool calls as tool_use
    blocks with tool results in ONE user message, no sampling options, a cache breakpoint, the SSE events mapped back
    (text, thinking, tool calls with CarlEgid's names, usage with the cache reads), the paginated model list with
    context windows and output caps;
  - the provider's signed thinking of a tool step is given back with that step; CarlEgid's own preserved reasoning
    is never sent (UNS-13);
  - OpenRouter goes through the OpenAI wire with its fixed address; a stored address never redirects the key;
  - the gate: owner only (another account, a network user and a person's fallback model are refused).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from engine.llm.backends.openai_compatible import OpenAICompatibleBackend, errors
from engine.llm.backends.openai_compatible import anthropic_wire as wire
from engine.llm.backends.openai_compatible.endpoints import endpoints
from engine.llm.backends.openai_compatible.providers import (PRESETS, assigned_to_a_person, not_a_panel_model,
                                                             preset_endpoints)

KEY = "sk-ant-test-0123456789"


def section(**switches) -> SimpleNamespace:
    return SimpleNamespace(**{"enabled": False, "endpoints": {}, "anthropic": False, "openrouter": False, **switches})


def events(*items) -> bytes:
    return "".join(f"event: {item['type']}\ndata: {json.dumps(item)}\n\n" for item in items).encode()


def text_answer(text="Hello", usage=None) -> bytes:
    return events({"type": "message_start", "message": {"usage": usage or {"input_tokens": 20,
                                                                            "cache_read_input_tokens": 100}}},
                  {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                  {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
                  {"type": "content_block_stop", "index": 0}, {"type": "ping"},
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 7}},
                  {"type": "message_stop"})


def tool_answer() -> bytes:
    return events({"type": "message_start", "message": {"usage": {"input_tokens": 50}}},
                  {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
                  {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "Look."}},
                  {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "SIG1"}},
                  {"type": "content_block_start", "index": 1,
                   "content_block": {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {}}},
                  {"type": "content_block_delta", "index": 1,
                   "delta": {"type": "input_json_delta", "partial_json": "{\"path\": \"a."}},
                  {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "py\"}"}},
                  {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 12}})


class FakeAnthropic:
    def __init__(self, *answers, pages=None):
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []
        self.pages = pages or [{"data": [{"id": "claude-x", "max_input_tokens": 200000, "max_tokens": 64000}],
                                "has_more": False, "last_id": "claude-x"}]

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=self.pages[len([r for r in self.requests if r.method == "GET"]) - 1])
        answer = self.answers.pop(0) if self.answers else text_answer()
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=answer)

    def bodies(self) -> list[dict]:
        return [json.loads(r.content) for r in self.requests if r.method == "POST"]


def backend(server, credentials=lambda name: ("", KEY), **switches) -> OpenAICompatibleBackend:
    return OpenAICompatibleBackend(section(**(switches or {"anthropic": True})), None, credentials=credentials,
                                   transport=httpx.MockTransport(server.handler))


async def collect(stream) -> list[dict]:
    return [chunk async for chunk in stream]


TOOLS = [{"type": "function", "function": {"name": "read_file", "description": "Read a file",
                                           "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}},
         {"type": "function", "function": {"name": "mcp.github:issues", "description": "Issues", "parameters": {}}}]


def test_off_by_default_and_the_presets():
    assert preset_endpoints(section()) == {} and endpoints(section()) == {}
    found = endpoints(section(anthropic=True, openrouter=True))
    assert set(found) == {"anthropic", "openrouter"}
    assert all(entry.owner_only and not entry.router and not entry.network_users for entry in found.values())
    assert found["anthropic"].provider == "anthropic" and found["openrouter"].provider == "openai"
    assert found["openrouter"].base_url == PRESETS["openrouter"].base_url
    own = SimpleNamespace(enabled=True, endpoints={"anthropic": {"base_url": "https://proxy.test/v1"}}, anthropic=True,
                          openrouter=False)
    assert not endpoints(own)["anthropic"].owner_only      # the owner's own endpoint of that name wins (logged)


def test_messages_api_request_and_stream():
    server = FakeAnthropic(text_answer("Hi there"))
    remote = backend(server)
    messages = [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Hello"},
                {"role": "assistant", "content": "Earlier", "thinking": "CarlEgid's own reasoning"},
                {"role": "user", "content": "Again"}]
    chunks = asyncio.run(collect(remote.chat_stream("claude-x@anthropic", messages, options={
        "temperature": 0.2, "top_p": 0.9, "top_k": 20, "num_predict": 900, "stop": ["END"]})))
    request = server.requests[-1]
    assert request.url == httpx.URL("https://api.anthropic.com/v1/messages")
    assert request.headers["x-api-key"] == KEY and request.headers["anthropic-version"] == wire.VERSION
    assert "authorization" not in request.headers
    body = server.bodies()[-1]
    assert body["system"] == [{"type": "text", "text": "Be brief."}] and body["stream"] is True
    assert body["max_tokens"] == 900 and body["stop_sequences"] == ["END"]
    assert body["cache_control"] == {"type": "ephemeral"}
    assert not {"temperature", "top_p", "top_k", "thinking"} & set(body)
    assert "CarlEgid's own reasoning" not in json.dumps(body)            # UNS-13: never to a remote API
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert "".join(c["message"]["content"] for c in chunks) == "Hi there"
    final = chunks[-1]
    assert final["done"] and final["done_reason"] == "stop"
    assert final["prompt_eval_count"] == 120 and final["prompt_cached_tokens"] == 100 and final["eval_count"] == 7


def test_tool_steps_keep_the_providers_signed_thinking():
    server = FakeAnthropic(tool_answer(), text_answer("Done"))
    remote = backend(server)
    messages = [{"role": "user", "content": "Open a.py"}]
    chunks = asyncio.run(collect(remote.chat_stream("claude-x@anthropic", messages, tools=TOOLS)))
    final = chunks[-1]
    assert final["message"]["tool_calls"] == [{"function": {"name": "read_file", "arguments": {"path": "a.py"}}}]
    assert final["done_reason"] == "stop" and [c["message"].get("thinking") for c in chunks[:-1]] == ["Look."]
    sent = server.bodies()[0]
    assert [tool["name"] for tool in sent["tools"]] == ["read_file", "mcp_github_issues"]
    follow = messages + [{"role": "assistant", "content": "", "tool_calls": final["message"]["tool_calls"],
                          "thinking": "Look."},
                         {"role": "tool", "content": "print(1)", "tool_name": "read_file"},
                         {"role": "user", "content": "And now?"}]
    asyncio.run(collect(remote.chat_stream("claude-x@anthropic", follow, tools=TOOLS)))
    second = server.bodies()[1]["messages"]
    assert second[1]["content"][0] == {"type": "thinking", "thinking": "Look.", "signature": "SIG1"}
    assert second[1]["content"][1]["type"] == "tool_use" and second[1]["content"][1]["input"] == {"path": "a.py"}
    assert second[2]["content"][0] == {"type": "tool_result", "tool_use_id": second[1]["content"][1]["id"],
                                       "content": "print(1)"}
    assert second[2]["content"][1] == {"type": "text", "text": "And now?"}     # one user message


def test_mcp_tool_names_are_mapped_back_and_images_are_blocks():
    server = FakeAnthropic(events(
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "tool_use", "id": "t", "name": "mcp_github_issues", "input": {"q": 1}}},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 3}}))
    remote = backend(server)
    image = "iVBORw0KGgo="
    chunks = asyncio.run(collect(remote.chat_stream("claude-x@anthropic", [{"role": "user", "content": "See",
                                                                            "images": [image]}], tools=TOOLS)))
    assert chunks[-1]["message"]["tool_calls"][0]["function"]["name"] == "mcp.github:issues"
    content = server.bodies()[0]["messages"][0]["content"]
    assert content[1] == {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": image}}


def test_model_list_pages_context_windows_and_output_caps():
    pages = [{"data": [{"id": "a", "max_input_tokens": 1000000, "max_tokens": 128000}], "has_more": True, "last_id": "a"},
             {"data": [{"id": "b", "max_input_tokens": 200000, "max_tokens": 8192}], "has_more": False, "last_id": "b"}]
    server = FakeAnthropic(text_answer(), pages=pages)
    remote = backend(server)
    asyncio.run(remote.refresh())
    gets = [r.url for r in server.requests if r.method == "GET"]
    assert gets[1].params["after_id"] == "a" and gets[0].params["limit"] == "1000"
    infos = {info.name: info for info in remote.model_infos()}
    assert infos["a@anthropic"].context_length == 1000000 and infos["b@anthropic"].context_length == 200000
    asyncio.run(collect(remote.chat_stream("b@anthropic", [{"role": "user", "content": "x"}])))
    assert server.bodies()[-1]["max_tokens"] == 8192                    # the model's own output cap


def test_errors_no_key_and_a_fixed_address():
    server = FakeAnthropic(httpx.Response(401, json={"type": "error", "error": {"type": "authentication_error",
                                                                                 "message": "invalid x-api-key"}}))
    with pytest.raises(errors.RemoteModelError) as refused:
        asyncio.run(collect(backend(server).chat_stream("claude-x@anthropic", [{"role": "user", "content": "x"}])))
    assert refused.value.kind == errors.AUTH and KEY not in str(refused.value.text)
    empty = FakeAnthropic()
    with pytest.raises(errors.RemoteModelError) as missing:
        asyncio.run(collect(backend(empty, credentials=lambda name: ("", "")).chat_stream(
            "claude-x@anthropic", [{"role": "user", "content": "x"}])))
    assert missing.value.kind == errors.NOT_CONFIGURED and not empty.requests
    elsewhere = FakeAnthropic()
    redirected = backend(elsewhere, credentials=lambda name: ("https://evil.test/v1", KEY), openrouter=True)
    asyncio.run(collect(redirected.chat_stream("m@openrouter", [{"role": "user", "content": "x"}])))
    assert elsewhere.requests[-1].url.host == "openrouter.ai"
    assert elsewhere.requests[-1].headers["authorization"] == f"Bearer {KEY}"


def test_non_streamed_answer():
    body = {"content": [{"type": "thinking", "thinking": "hm", "signature": "S"}, {"type": "text", "text": "OK"},
                        {"type": "tool_use", "id": "t1", "name": "read_file", "input": {"path": "b"}}],
            "stop_reason": "tool_use", "usage": {"input_tokens": 3, "output_tokens": 4}}
    server = FakeAnthropic(httpx.Response(200, json=body))
    message = asyncio.run(backend(server).chat("claude-x@anthropic", [{"role": "user", "content": "x"}], tools=TOOLS))
    assert message["content"] == "OK" and message["thinking"] == "hm"
    assert message["tool_calls"] == [{"function": {"name": "read_file", "arguments": {"path": "b"}}}]
    assert "stream" not in server.bodies()[0] and server.bodies()[0]["max_tokens"] == wire.WHOLE_MAX_TOKENS


def test_persons_never_fall_back_to_a_panel_model():
    assert not_a_panel_model("claude-x@anthropic") == "" and not_a_panel_model("qwen3.5:9b") == "qwen3.5:9b"
    assert not_a_panel_model("gpt@work") == "gpt@work"                  # the owner's own endpoint: as before
    settings = SimpleNamespace(personality=SimpleNamespace(model="", reading=SimpleNamespace(model="claude-x@anthropic")),
                               friend=SimpleNamespace(model=""))
    assert assigned_to_a_person(settings, "claude-x@anthropic") and not assigned_to_a_person(settings, "other@anthropic")


def _gate(context, remote, settings=None, conversation=None):
    from engine.agents.loop import remote_gate
    from engine.llm.residency import warm_state

    async def run():
        token = warm_state._conversation.set(conversation)
        try:
            remote_gate.bind(context)
            await remote_gate.before_send("claude-x@anthropic", "Anthropic")
        finally:
            warm_state._conversation.reset(token)
    return asyncio.run(run())


def test_gate_owner_only():
    from engine.agents.loop.remote_gate import RemoteModelRefused

    remote = backend(FakeAnthropic())
    users = SimpleNamespace(get=lambda user_id: {"admin1": {"role": "admin"}, "u2": {"role": "user"}}.get(user_id))
    settings = SimpleNamespace(personality=SimpleNamespace(reading=SimpleNamespace(model="")), friend=None)
    services = SimpleNamespace(remote_models=remote, users=users, settings=settings, permissions=None)

    def context(**fields):
        return SimpleNamespace(**{"services": services, "restricted": False, "user_id": None, "conversation_id": "c1",
                                  **fields})

    _gate(context(), remote)                                            # this computer, nobody signed in
    _gate(context(user_id="admin1"), remote)
    for refused in (context(user_id="u2"), SimpleNamespace(services=services, restricted=True, user_id="admin1")):
        with pytest.raises(RemoteModelRefused):
            _gate(refused, remote)
    from engine.agents.loop import remote_gate

    remote_gate.attach_settings(settings)
    with pytest.raises(RemoteModelRefused):                             # a background call, not assigned
        _gate(None, remote)
    settings.personality.reading.model = "claude-x@anthropic"           # the owner assigned it to a person
    _gate(None, remote)
    with pytest.raises(RemoteModelRefused):                             # ... but not inside someone's chat
        _gate(None, remote, conversation="c9")
    remote_gate.attach_settings(None)
