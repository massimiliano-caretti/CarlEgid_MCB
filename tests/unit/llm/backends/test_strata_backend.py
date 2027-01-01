"""
A Strata server on this computer (remote_models.strata, engine/llm/backends/openai_compatible/strata.py and
local_server.py) against a fake server behind an httpx MockTransport (no network, Strata is not needed, no GPU):

  - off by default; port 8797; the setting read from YAML-like dicts, unknown keys refused; colibrì, vLLM and Strata
    side by side;
  - loopback only: any other address is refused and lists nothing;
  - on + running: GET /health at the server's root, then its model list as "<model>@strata" with its listed context
    (tools on, "thinking", never the router, never network users, local GPU);
  - not running: nothing listed, no error raised, the error names `strata serve`;
  - reasoning: `reasoning_effort` low / medium / high from the turn's effort when it thinks, "none" when it does not,
    nothing without a choice; never enable_thinking nor chat_template_kwargs;
  - a chat goes to <url>/chat/completions with the tools, "Authorization: Bearer" only when api_key_env names a set
    variable;
  - the gate: a network user is refused, a confidential chat is not asked (nothing leaves the computer).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from engine.core.settings.models import (LOCAL_SERVER_SETTINGS, STRATA_START_COMMAND, RemoteModelsSettings,
                                         StrataSettings, local_server_settings, strata_settings)
from engine.llm.backends.openai_compatible import OpenAICompatibleBackend, local_server, strata, wire
from engine.llm.backends.openai_compatible.endpoints import EFFORT_LEVEL, endpoints

URL = "http://127.0.0.1:8797/v1"
MODELS = {"object": "list", "data": [{"id": "inkling-2-mini-sq-10", "object": "model", "owned_by": "strata",
                                      "context_length": 131072}]}
REASONING_KEYS = ("reasoning_effort", "enable_thinking", "chat_template_kwargs", "think")


def section(**values) -> RemoteModelsSettings:
    return RemoteModelsSettings(strata={"enabled": True, "url": URL, **values})


class FakeStrata:
    """GET /health ({"loaded": ...}), GET /v1/models, POST /v1/chat/completions; `up` False = not running."""

    def __init__(self, up: bool = True, health_status: int = 200):
        self.up, self.health_status = up, health_status
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if not self.up:
            raise httpx.ConnectError("connection refused", request=request)
        if request.url.path == "/health":
            return httpx.Response(self.health_status, json={"status": "ok", "loaded": False})
        if request.method == "GET" and request.url.path == "/v1/models":
            return httpx.Response(200, json=MODELS)
        if not json.loads(request.content).get("stream"):
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ciao",
                                                                      "reasoning_content": "pensiero"},
                                                          "finish_reason": "stop"}]})
        chunks = [{"choices": [{"index": 0, "delta": {"reasoning_content": "pensiero"}, "finish_reason": None}]},
                  {"choices": [{"index": 0, "delta": {"content": "ciao"}, "finish_reason": None}]},
                  {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                   "usage": {"prompt_tokens": 5, "completion_tokens": 2}}]
        body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())

    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]

    def bodies(self) -> list[dict]:
        return [json.loads(request.content) for request in self.requests if request.method == "POST"]


def backend_for(server: FakeStrata, remote=None, effort=None) -> OpenAICompatibleBackend:
    return OpenAICompatibleBackend(remote or section(), None, default_context=16384, effort=effort,
                                   transport=httpx.MockTransport(server.handler))


async def collect(stream) -> list[dict]:
    return [chunk async for chunk in stream]


MODEL = "inkling-2-mini-sq-10@strata"
MESSAGES = [{"role": "user", "content": "ciao"}]


# --------------------------------------------------------------------------- #
# Setting
# --------------------------------------------------------------------------- #

def test_off_by_default_and_the_setting():
    defaults = StrataSettings()
    assert RemoteModelsSettings().strata == defaults and not defaults.enabled
    assert defaults.url == strata.DEFAULT_URL == URL and ":8797/" in URL and defaults.api_key_env == ""
    assert defaults.context_window == 0 and not defaults.vision and defaults.same_as == {}
    assert defaults.model_path == "" and defaults.model_id == "" and defaults.start_command == STRATA_START_COMMAND
    assert "--offline" in STRATA_START_COMMAND and "{model_path}" in STRATA_START_COMMAND
    with pytest.raises(ValueError, match="remote_models.strata"):
        strata_settings({"enabled": True, "adress": URL})
    with pytest.raises(ValueError, match="remote_models.strata"):
        RemoteModelsSettings(strata={"vram_gb": 6})
    assert set(LOCAL_SERVER_SETTINGS) == set(local_server.SERVERS) == {"colibri", "vllm", "strata"}
    assert local_server_settings("strata", None) == StrataSettings()
    from engine.core.settings.loading import _build_settings
    settings = _build_settings({"remote_models": {"strata": {"enabled": True, "same_as": {"a-sq-10": "a:9b"}}}})
    assert isinstance(settings.remote_models.strata, StrataSettings) and settings.remote_models.strata.enabled
    assert settings.remote_models.strata.same_as == {"a-sq-10": "a:9b"}
    assert not settings.remote_models.colibri.enabled and not settings.remote_models.vllm.enabled


def test_its_endpoint_rules():
    assert endpoints(SimpleNamespace(enabled=False, endpoints={}, strata={"enabled": False})) == {}
    entry = endpoints(section())["strata"]
    assert entry.base_url == URL and entry.local_gpu and entry.tools and not entry.router
    assert not entry.network_users and not entry.owner_only and not entry.vision and entry.timeout_s == 600
    assert entry.reasoning == EFFORT_LEVEL == local_server.STRATA.reasoning
    assert endpoints(section(vision=True))["strata"].vision
    every = endpoints(RemoteModelsSettings(colibri={"enabled": True}, vllm={"enabled": True},
                                           strata={"enabled": True}))
    assert set(every) == {"colibri", "vllm", "strata"} and all(item.local_gpu for item in every.values())
    assert strata.switched_on(section()) and not strata.switched_on(RemoteModelsSettings())
    assert set(strata.strata_endpoints(section())) == {"strata"}


@pytest.mark.parametrize("url", ["http://192.168.1.5:8797/v1", "https://example.com/v1", "http://0.0.0.0:8797/v1"])
def test_any_other_address_is_refused_and_never_asked(url):
    server = FakeStrata()
    assert local_server.loopback_problem(url) and endpoints(section(url=url)) == {}
    backend = backend_for(server, remote=section(url=url))
    asyncio.run(backend.refresh())
    assert backend.endpoints == {} and server.requests == [] and not backend.handles(MODEL)


# --------------------------------------------------------------------------- #
# Listing
# --------------------------------------------------------------------------- #

def test_on_and_running_lists_its_model_with_its_context():
    server = FakeStrata()
    backend = backend_for(server)
    asyncio.run(backend.refresh())
    assert server.paths() == ["/health", "/v1/models"]
    infos = {info.name: info for info in backend.model_infos()}
    assert set(infos) == {MODEL}
    assert infos[MODEL].context_length == 131072 and infos[MODEL].capabilities == ["tools", "thinking"]
    assert backend.handles(MODEL) and backend.uses_local_gpu(MODEL) and backend.stays_local(MODEL)
    assert not backend.routable(MODEL) and not backend.network_allowed(MODEL)
    assert backend.reachable == {"strata": True} and backend.errors == {}


@pytest.mark.parametrize("server", [FakeStrata(up=False), FakeStrata(health_status=503)])
def test_not_running_lists_nothing_and_raises_nothing(server, caplog):
    backend = backend_for(server)
    for _ in range(2):
        asyncio.run(backend.refresh())
    assert backend.model_infos() == [] and backend.reachable == {"strata": False}
    assert "strata serve" in backend.errors["strata"] and "Strata" in backend.errors["strata"]
    assert "/v1/models" not in server.paths()
    assert not [record for record in caplog.records if record.levelname in ("WARNING", "ERROR")]


# --------------------------------------------------------------------------- #
# Reasoning
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("think, effort, fields", [
    (None, "deep", {}),
    (False, "deep", {"reasoning_effort": "none"}),
    (True, "fast", {"reasoning_effort": "low"}),
    (True, "normal", {"reasoning_effort": "medium"}),
    (True, "heavy", {"reasoning_effort": "high"}),
    (True, "", {"reasoning_effort": "medium"}),
])
def test_reasoning_fields(think, effort, fields):
    assert wire.reasoning_fields(EFFORT_LEVEL, think, effort) == fields


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("think, expected", [(True, "high"), (False, "none"), (None, None)])
def test_a_request_carries_reasoning_effort_only(stream, think, expected):
    server = FakeStrata()
    backend = backend_for(server, effort=lambda: "deep")
    if stream:
        chunks = asyncio.run(collect(backend.chat_stream(MODEL, MESSAGES, think=think)))
        assert "".join(chunk.get("message", {}).get("thinking", "") or "" for chunk in chunks) == "pensiero"
    else:
        assert asyncio.run(backend.chat(MODEL, MESSAGES, think=think))["content"] == "ciao"
    body = server.bodies()[-1]
    assert body.get("reasoning_effort") == expected
    assert not [key for key in REASONING_KEYS if key != "reasoning_effort" and key in body]


# --------------------------------------------------------------------------- #
# Chat
# --------------------------------------------------------------------------- #

def test_a_chat_goes_to_its_address_with_the_tools_and_the_key_only_when_set(monkeypatch):
    tools = [{"type": "function", "function": {"name": "read_file", "description": "Read",
                                               "parameters": {"type": "object", "properties": {}}}}]
    server = FakeStrata()
    monkeypatch.delenv("STRATA_API_KEY", raising=False)
    asyncio.run(collect(backend_for(server, remote=section(api_key_env="STRATA_API_KEY")).chat_stream(
        MODEL, MESSAGES, tools=tools)))
    post = [request for request in server.requests if request.method == "POST"][-1]
    assert str(post.url) == f"{URL}/chat/completions" and "authorization" not in post.headers
    body = json.loads(post.content)
    assert body["model"] == "inkling-2-mini-sq-10" and body["tools"][0]["function"]["name"] == "read_file"
    monkeypatch.setenv("STRATA_API_KEY", "strata-secret-1")
    asyncio.run(collect(backend_for(server, remote=section(api_key_env="STRATA_API_KEY")).chat_stream(
        MODEL, MESSAGES)))
    assert server.requests[-1].headers["authorization"] == "Bearer strata-secret-1"


def test_gate_network_users_refused_confidential_chats_not_asked(monkeypatch):
    from engine.agents.loop import remote_gate
    from engine.agents.loop.remote_gate import RemoteModelRefused

    monkeypatch.setattr(remote_gate, "sensitive_categories", lambda context: ["finance"])   # a confidential chat
    backend = backend_for(FakeStrata())
    services = SimpleNamespace(remote_models=backend, permissions=None, settings=None)

    def gate(restricted: bool) -> None:
        context = SimpleNamespace(services=services, restricted=restricted, user_id=None, conversation_id="c1")

        async def run():
            remote_gate.bind(context)
            await remote_gate.before_send(MODEL, URL)
        asyncio.run(run())

    gate(False)                                          # no permission service: an off-machine chat would be refused
    with pytest.raises(RemoteModelRefused):
        gate(True)
