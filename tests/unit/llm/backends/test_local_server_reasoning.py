"""
The turn's reasoning choice on the servers on this computer (engine/llm/backends/openai_compatible: local_server.py
SERVERS[...].reasoning, wire.reasoning_fields), against a fake server behind an httpx MockTransport (no GPU, no
network, neither colibrì nor vLLM is needed):

  - colibrì: think on -> `reasoning_effort` from the turn's effort (fast low, normal medium, deep / heavy high, no
    turn medium); think off -> `enable_thinking: false` and no `reasoning_effort`; no choice -> nothing;
  - vLLM: think on / off -> `chat_template_kwargs: {"enable_thinking": ...}`, never `reasoning_effort`; no choice ->
    nothing;
  - the models of both are listed with the "thinking" capability (the agent loop decides `think` for them as for an
    Ollama thinking model); an owner's endpoint and a panel connection are unchanged: no capability, no field, and
    a `reasoning` key in remote_models.endpoints is ignored;
  - the reasoning a server returns (reasoning_content / reasoning) is still read as thinking;
  - remote_gate.turn_effort: the bound turn's effort, "" outside a turn.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
from types import SimpleNamespace

import httpx
import pytest

from engine.core.settings.models import RemoteModelsSettings
from engine.llm.backends.openai_compatible import OpenAICompatibleBackend, local_server, wire
from engine.llm.backends.openai_compatible.endpoints import EFFORT_FIELD, TEMPLATE_SWITCH, endpoints

MESSAGES = [{"role": "user", "content": "ciao"}]
REASONING_KEYS = ("reasoning_effort", "enable_thinking", "chat_template_kwargs", "think")


class FakeServer:
    """GET /health, GET /v1/models, POST /v1/chat/completions; the answer streams a reasoning piece then the text."""

    def __init__(self, model: str, reasoning_key: str = "reasoning_content"):
        self.model, self.reasoning_key = model, reasoning_key
        self.bodies: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200)
        if request.method == "GET" and request.url.path.endswith("/models"):
            return httpx.Response(200, json={"object": "list", "data": [{"id": self.model}]})
        body = json.loads(request.content)
        self.bodies.append(body)
        if not body.get("stream"):
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ciao",
                                                                      self.reasoning_key: "pensiero"},
                                                          "finish_reason": "stop"}]})
        chunks = [{"choices": [{"index": 0, "delta": {self.reasoning_key: "pensiero"}, "finish_reason": None}]},
                  {"choices": [{"index": 0, "delta": {"content": "ciao"}, "finish_reason": None}]},
                  {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                   "usage": {"prompt_tokens": 5, "completion_tokens": 2}}]
        text = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=text.encode())


def backend_for(server: FakeServer, remote, effort=None) -> OpenAICompatibleBackend:
    backend = OpenAICompatibleBackend(remote, None, default_context=16384, effort=effort,
                                      credentials=lambda name: ("http://127.0.0.1:9/v1", "key"),
                                      transport=httpx.MockTransport(server.handler))
    backend.fake = server                                   # the requests it received (sent)
    return backend


def colibri() -> RemoteModelsSettings:
    return RemoteModelsSettings(colibri={"enabled": True})


def vllm() -> RemoteModelsSettings:
    return RemoteModelsSettings(vllm={"enabled": True})


def owner_endpoint(**extra) -> SimpleNamespace:
    return SimpleNamespace(enabled=True, endpoints={"work": {"base_url": "http://127.0.0.1:9/v1", **extra}})


async def collect(stream) -> list[dict]:
    return [chunk async for chunk in stream]


def sent(backend, model: str, think, *, stream: bool = True) -> dict:
    """The body of one request (streamed or not) with this think flag."""
    server = backend.fake
    if stream:
        asyncio.run(collect(backend.chat_stream(model, MESSAGES, think=think)))
    else:
        asyncio.run(backend.chat(model, MESSAGES, think=think))
    return server.bodies[-1]


# --------------------------------------------------------------------------- #
# The table of each server
# --------------------------------------------------------------------------- #

def test_each_local_server_names_its_reasoning_fields():
    assert local_server.COLIBRI.reasoning == EFFORT_FIELD and local_server.VLLM.reasoning == TEMPLATE_SWITCH
    assert all(server.reasoning for server in local_server.SERVERS.values())
    assert local_server.server_of("handmade").reasoning == ""              # a server started by hand: nothing
    both = endpoints(RemoteModelsSettings(colibri={"enabled": True}, vllm={"enabled": True}))
    assert both["colibri"].reasoning == EFFORT_FIELD and both["vllm"].reasoning == TEMPLATE_SWITCH


@pytest.mark.parametrize("style, think, effort, fields", [
    (EFFORT_FIELD, None, "deep", {}),
    (EFFORT_FIELD, False, "deep", {"enable_thinking": False}),
    (EFFORT_FIELD, True, "fast", {"reasoning_effort": "low"}),
    (EFFORT_FIELD, True, "normal", {"reasoning_effort": "medium"}),
    (EFFORT_FIELD, True, "deep", {"reasoning_effort": "high"}),
    (EFFORT_FIELD, True, "heavy", {"reasoning_effort": "high"}),
    (EFFORT_FIELD, True, "max", {"reasoning_effort": "high"}),          # Claude's names too
    (EFFORT_FIELD, True, "", {"reasoning_effort": "medium"}),           # no turn: the normal effort's
    (EFFORT_FIELD, True, "auto", {"reasoning_effort": "medium"}),
    (TEMPLATE_SWITCH, None, "deep", {}),
    (TEMPLATE_SWITCH, False, "normal", {"chat_template_kwargs": {"enable_thinking": False}}),
    (TEMPLATE_SWITCH, True, "fast", {"chat_template_kwargs": {"enable_thinking": True}}),
    (TEMPLATE_SWITCH, True, "heavy", {"chat_template_kwargs": {"enable_thinking": True}}),
    ("", True, "deep", {}),
    ("", False, "deep", {}),
])
def test_reasoning_fields(style, think, effort, fields):
    assert wire.reasoning_fields(style, think, effort) == fields


# --------------------------------------------------------------------------- #
# colibrì
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("effort, level", [("fast", "low"), ("normal", "medium"), ("deep", "high"),
                                           ("heavy", "high")])
@pytest.mark.parametrize("stream", [True, False])
def test_colibri_thinking_on_sends_the_turns_effort(effort, level, stream):
    backend = backend_for(FakeServer("glm-5.2"), colibri(), effort=lambda: effort)
    body = sent(backend, "glm-5.2@colibri", True, stream=stream)
    assert body["reasoning_effort"] == level
    assert "enable_thinking" not in body and "chat_template_kwargs" not in body


@pytest.mark.parametrize("stream", [True, False])
def test_colibri_thinking_off_and_no_choice(stream):
    backend = backend_for(FakeServer("glm-5.2"), colibri(), effort=lambda: "deep")
    off = sent(backend, "glm-5.2@colibri", False, stream=stream)
    assert off["enable_thinking"] is False and "reasoning_effort" not in off and "chat_template_kwargs" not in off
    unset = sent(backend, "glm-5.2@colibri", None, stream=stream)
    assert not any(key in unset for key in REASONING_KEYS)


def test_colibri_without_a_turn_or_with_a_failing_effort_reader_thinks_at_medium():
    assert sent(backend_for(FakeServer("m"), colibri()), "m@colibri", True)["reasoning_effort"] == "medium"

    def broken() -> str:
        raise RuntimeError("no turn")

    assert sent(backend_for(FakeServer("m"), colibri(), effort=broken), "m@colibri", True)["reasoning_effort"] == "medium"


# --------------------------------------------------------------------------- #
# vLLM
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("effort", ["fast", "normal", "deep", "heavy"])
@pytest.mark.parametrize("think", [True, False])
def test_vllm_switches_the_templates_thinking(effort, think):
    backend = backend_for(FakeServer("qwen3-4b"), vllm(), effort=lambda: effort)
    body = sent(backend, "qwen3-4b@vllm", think)
    assert body["chat_template_kwargs"] == {"enable_thinking": think}
    assert "reasoning_effort" not in body and "enable_thinking" not in body


def test_vllm_without_a_choice_keeps_its_default():
    body = sent(backend_for(FakeServer("qwen3-4b"), vllm(), effort=lambda: "deep"), "qwen3-4b@vllm", None,
                stream=False)
    assert not any(key in body for key in REASONING_KEYS)


# --------------------------------------------------------------------------- #
# The reasoning returned, the capability, the remote endpoints
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("key", ["reasoning_content", "reasoning"])
def test_the_returned_reasoning_is_still_read(key):
    backend = backend_for(FakeServer("qwen3-4b", reasoning_key=key), vllm(), effort=lambda: "deep")
    chunks = asyncio.run(collect(backend.chat_stream("qwen3-4b@vllm", MESSAGES, think=True)))
    assert "".join(chunk.get("message", {}).get("thinking", "") for chunk in chunks[:-1]) == "pensiero"
    message = asyncio.run(backend.chat("qwen3-4b@vllm", MESSAGES, think=True))
    assert message["thinking"] == "pensiero" and message["content"] == "ciao"


def test_local_server_models_have_the_thinking_capability_remote_ones_do_not():
    from engine.llm.catalogue.model_families import thinking_supported

    local = backend_for(FakeServer("qwen3-4b"), RemoteModelsSettings(enabled=True, colibri={"enabled": True},
                                                                      vllm={"enabled": True}))
    asyncio.run(local.refresh())
    infos = {info.name: info for info in local.model_infos()}
    assert infos["qwen3-4b@vllm"].has_thinking and infos["qwen3-4b@colibri"].has_thinking
    assert thinking_supported(infos["qwen3-4b@vllm"]) and thinking_supported(infos["qwen3-4b@colibri"])
    remote = backend_for(FakeServer("coder-x"), owner_endpoint(models=["coder-x"], reasoning=EFFORT_FIELD))
    [info] = remote.model_infos()
    assert info.name == "coder-x@work" and info.capabilities == ["tools"] and not info.has_thinking
    assert remote.endpoints["work"].reasoning == ""                    # not a setting of the owner's endpoints


@pytest.mark.parametrize("think", [True, False, None])
def test_an_owners_endpoint_gets_no_reasoning_field(think):
    backend = backend_for(FakeServer("coder-x"), owner_endpoint(models=["coder-x"]), effort=lambda: "deep")
    for stream in (True, False):
        body = sent(backend, "coder-x@work", think, stream=stream)
        assert not any(key in body for key in REASONING_KEYS)


# --------------------------------------------------------------------------- #
# The turn's effort
# --------------------------------------------------------------------------- #

def test_turn_effort_reads_the_bound_turn():
    from engine.agents.loop import remote_gate

    def in_a_task(context) -> str:
        if context is not None:
            remote_gate.bind(context)
        return remote_gate.turn_effort()

    assert contextvars.Context().run(in_a_task, None) == ""
    assert contextvars.Context().run(in_a_task, SimpleNamespace(effort="deep")) == "deep"
    assert contextvars.Context().run(in_a_task, SimpleNamespace()) == ""
