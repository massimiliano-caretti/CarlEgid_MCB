"""
A vLLM server on this computer (remote_models.vllm, engine/llm/backends/openai_compatible/vllm.py and
local_server.py) against a fake server behind an httpx MockTransport (no network, vLLM is not needed, no GPU):

  - off by default; the setting read from YAML-like dicts, unknown keys refused; colibrì and vLLM side by side;
  - loopback only: any other address is refused and lists nothing;
  - on + running: GET /health at the server's root, then its model list as "<model>@vllm" with max_model_len as the
    context window (tools on, vision only when set, never the router, never network users, not a panel connection,
    local GPU);
  - not running: nothing listed, nothing asked beyond /health, no error raised, the error names `vllm serve`;
  - a chat goes to <url>/chat/completions, "Authorization: Bearer" only when api_key_env names a set variable, under
    the GPU coordinator's shared use;
  - the gate: a network user is refused, a confidential chat is not asked (nothing leaves the computer);
  - the engine attaches the backend when only vLLM is on.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from engine.core.settings.models import (LOCAL_SERVER_SETTINGS, RemoteModelsSettings, VllmSettings,
                                         local_server_settings, vllm_settings)
from engine.llm.backends.openai_compatible import OpenAICompatibleBackend, local_server, vllm
from engine.llm.backends.openai_compatible.endpoints import endpoints
from engine.llm.residency.gpu_coordinator import GpuCoordinator

URL = "http://127.0.0.1:8787/v1"
MODELS = {"object": "list", "data": [{"id": "qwen3-4b", "object": "model", "owned_by": "vllm",
                                      "max_model_len": 8192}]}


def section(**vllm_values) -> RemoteModelsSettings:
    return RemoteModelsSettings(vllm={"enabled": True, "url": URL, **vllm_values})


class FakeVllm:
    """GET /health, GET /v1/models, POST /v1/chat/completions (one streamed answer); `up` False = not running."""

    def __init__(self, up: bool = True, health_status: int = 200, gpu: GpuCoordinator | None = None):
        self.up, self.health_status, self.gpu = up, health_status, gpu
        self.requests: list[httpx.Request] = []
        self.shared_during_chat: list[int] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if not self.up:
            raise httpx.ConnectError("connection refused", request=request)
        if request.url.path == "/health":
            return httpx.Response(self.health_status)             # vLLM answers 200 with an empty body
        if request.method == "GET" and request.url.path == "/v1/models":
            return httpx.Response(200, json=MODELS)
        if self.gpu is not None:
            self.shared_during_chat.append(self.gpu.requests_in_progress)
        if not json.loads(request.content).get("stream"):
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ciao"},
                                                          "finish_reason": "stop"}]})
        chunks = [{"choices": [{"index": 0, "delta": {"content": "ciao"}, "finish_reason": None}]},
                  {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                   "usage": {"prompt_tokens": 5, "completion_tokens": 1}}]
        body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())

    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]


def backend_for(server: FakeVllm, remote=None, ollama=None, credentials=None) -> OpenAICompatibleBackend:
    return OpenAICompatibleBackend(remote or section(), ollama, default_context=16384, credentials=credentials,
                                   transport=httpx.MockTransport(server.handler))


async def collect(stream) -> list[dict]:
    return [chunk async for chunk in stream]


# --------------------------------------------------------------------------- #
# Setting
# --------------------------------------------------------------------------- #

def test_off_by_default_and_the_setting():
    assert RemoteModelsSettings().vllm == VllmSettings() and not VllmSettings().enabled
    defaults = VllmSettings()
    assert defaults.url == vllm.DEFAULT_URL == URL and defaults.api_key_env == "" and not defaults.vision
    assert defaults.context_window == 0 and defaults.timeout_s == 300
    assert endpoints(SimpleNamespace(enabled=False, endpoints={}, vllm={"enabled": False})) == {}
    with pytest.raises(ValueError, match="remote_models.vllm"):
        vllm_settings({"enabled": True, "adress": URL})
    with pytest.raises(ValueError, match="remote_models.vllm"):
        RemoteModelsSettings(vllm={"gpu_memory_utilization": 0.85})
    assert set(LOCAL_SERVER_SETTINGS) == set(local_server.SERVERS) == {"colibri", "vllm", "strata"}
    assert local_server_settings("vllm", None) == VllmSettings()
    from engine.core.settings.loading import _build_settings
    settings = _build_settings({"remote_models": {"vllm": {"enabled": True, "api_key_env": "VLLM_API_KEY"}}})
    assert isinstance(settings.remote_models.vllm, VllmSettings) and settings.remote_models.vllm.enabled
    assert not settings.remote_models.colibri.enabled


def test_its_endpoint_rules():
    entry = endpoints(section())["vllm"]
    assert entry.base_url == URL and entry.local_gpu and entry.tools and not entry.router
    assert not entry.network_users and not entry.owner_only and not entry.vision and entry.timeout_s == 300
    assert endpoints(section(vision=True, timeout_s=90, context_window=4096))["vllm"].vision
    assert endpoints(section(timeout_s=90))["vllm"].timeout_s == 90
    own = SimpleNamespace(enabled=True, endpoints={"vllm": {"base_url": "http://127.0.0.1:9/v1"}},
                          vllm=VllmSettings(enabled=True))
    assert not endpoints(own)["vllm"].local_gpu           # the owner's own endpoint of that name wins (logged)


def test_colibri_and_vllm_side_by_side():
    both = RemoteModelsSettings(colibri={"enabled": True}, vllm={"enabled": True})
    found = endpoints(both)
    assert set(found) == {"colibri", "vllm"} and all(entry.local_gpu for entry in found.values())
    assert found["colibri"].base_url == "http://127.0.0.1:8000/v1" and found["vllm"].base_url == URL


def test_the_engine_attaches_the_backend_when_only_vllm_is_on(monkeypatch):
    from engine.app import container
    import engine.llm.backends.openai_compatible as package

    attached = []
    monkeypatch.setattr(package, "attach_remote_models", lambda services, **kwargs: attached.append(1) or "backend")
    for remote, expected in ((RemoteModelsSettings(), None), (section(), "backend")):
        services = SimpleNamespace(settings=SimpleNamespace(remote_models=remote), remote_models=None)
        container._attach_remote_models(services)
        assert services.remote_models == expected
    assert attached == [1]


# --------------------------------------------------------------------------- #
# Loopback only
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("url", ["http://127.0.0.1:8787/v1", "http://localhost:8787/v1", "http://[::1]:8787/v1"])
def test_loopback_addresses_are_accepted(url):
    assert local_server.loopback_problem(url) == "" and "vllm" in endpoints(section(url=url))


@pytest.mark.parametrize("url", ["http://192.168.1.5:8787/v1", "https://example.com/v1", "http://0.0.0.0:8787/v1",
                                 "127.0.0.1:8787"])
def test_any_other_address_is_refused(url):
    assert local_server.loopback_problem(url) and endpoints(section(url=url)) == {}


def test_a_refused_address_never_receives_a_request():
    server = FakeVllm()
    backend = backend_for(server, remote=section(url="http://10.0.0.2:8787/v1"))
    asyncio.run(backend.refresh())
    assert backend.endpoints == {} and server.requests == [] and not backend.handles("x@vllm")


# --------------------------------------------------------------------------- #
# Listing
# --------------------------------------------------------------------------- #

def test_on_and_running_lists_its_models_with_max_model_len():
    server = FakeVllm()
    backend = backend_for(server)
    asyncio.run(backend.refresh())
    assert server.paths() == ["/health", "/v1/models"]
    infos = {info.name: info for info in backend.model_infos()}
    assert set(infos) == {"qwen3-4b@vllm"}
    info = infos["qwen3-4b@vllm"]
    assert info.context_length == 8192 and info.capabilities == ["tools", "thinking"] and info.source == "remote"
    name = "qwen3-4b@vllm"
    assert backend.handles(name) and backend.uses_local_gpu(name) and backend.stays_local(name)
    assert not backend.routable(name) and not backend.network_allowed(name) and not backend.owner_only(name)
    assert backend.reachable == {"vllm": True} and backend.errors == {}


def test_vision_and_the_configured_context_window():
    server = FakeVllm()
    backend = backend_for(server, remote=section(vision=True, context_window=4096))
    MODELS["data"].append({"id": "no-length"})
    try:
        asyncio.run(backend.refresh())
        infos = {info.name: info for info in backend.model_infos()}
    finally:
        MODELS["data"].pop()
    assert infos["qwen3-4b@vllm"].capabilities == ["tools", "vision", "thinking"]
    assert infos["qwen3-4b@vllm"].context_length == 8192 and infos["no-length@vllm"].context_length == 4096


@pytest.mark.parametrize("server", [FakeVllm(up=False), FakeVllm(health_status=503)])
def test_not_running_lists_nothing_and_raises_nothing(server, caplog):
    backend = backend_for(server)
    for _ in range(3):
        asyncio.run(backend.refresh())
    assert backend.model_infos() == [] and backend.reachable == {"vllm": False}
    assert "vllm serve" in backend.errors["vllm"] and "vLLM" in backend.errors["vllm"]
    assert "/v1/models" not in server.paths()
    assert not [record for record in caplog.records if record.levelname in ("WARNING", "ERROR")]
    probe = asyncio.run(backend.probe("vllm"))
    assert not probe["ok"] and probe["models"] == 0 and probe["kind"] == "unreachable"


def test_a_server_that_stops_drops_its_models():
    server = FakeVllm()
    backend = backend_for(server)
    asyncio.run(backend.refresh())
    assert len(backend.model_infos()) == 1
    server.up = False
    asyncio.run(backend.refresh())
    assert backend.model_infos() == []
    server.up = True
    asyncio.run(backend.refresh())
    assert len(backend.model_infos()) == 1 and "vllm" not in backend.errors


# --------------------------------------------------------------------------- #
# Chat
# --------------------------------------------------------------------------- #

def _chat(backend) -> list[dict]:
    return asyncio.run(collect(backend.chat_stream("qwen3-4b@vllm", [{"role": "user", "content": "ciao"}])))


def test_a_chat_goes_to_its_address_without_a_key(monkeypatch):
    monkeypatch.delenv("VLLM_API_KEY", raising=False)
    server = FakeVllm()
    stored = lambda name: ("https://elsewhere.example/v1", "")       # noqa: E731 - a stored address never redirects
    chunks = _chat(backend_for(server, credentials=stored))
    post = [request for request in server.requests if request.method == "POST"][0]
    assert str(post.url) == f"{URL}/chat/completions" and "authorization" not in post.headers
    assert json.loads(post.content)["model"] == "qwen3-4b"
    assert chunks[-1]["done"] and "".join(chunk.get("message", {}).get("content", "") for chunk in chunks[:-1]) == "ciao"


def test_the_key_header_only_when_its_variable_is_set(monkeypatch):
    server = FakeVllm()
    monkeypatch.delenv("VLLM_API_KEY", raising=False)
    _chat(backend_for(server, remote=section(api_key_env="VLLM_API_KEY")))
    assert "authorization" not in server.requests[-1].headers
    monkeypatch.setenv("VLLM_API_KEY", "vllm-secret-1")
    _chat(backend_for(server, remote=section(api_key_env="VLLM_API_KEY")))
    assert server.requests[-1].headers["authorization"] == "Bearer vllm-secret-1"


def test_tool_definitions_are_sent():
    server = FakeVllm()
    tools = [{"type": "function", "function": {"name": "read_file", "description": "Read",
                                               "parameters": {"type": "object", "properties": {}}}}]
    asyncio.run(collect(backend_for(server).chat_stream("qwen3-4b@vllm", [{"role": "user", "content": "x"}],
                                                        tools=tools)))
    assert json.loads(server.requests[-1].content)["tools"][0]["function"]["name"] == "read_file"


def test_a_chat_holds_the_gpu_coordinators_shared_use():
    gpu = GpuCoordinator()
    server = FakeVllm(gpu=gpu)
    _chat(backend_for(server, ollama=SimpleNamespace(gpu=gpu)))
    assert server.shared_during_chat == [1] and gpu.requests_in_progress == 0
    message = asyncio.run(backend_for(server, ollama=SimpleNamespace(gpu=gpu)).chat(
        "qwen3-4b@vllm", [{"role": "user", "content": "x"}]))
    assert message["content"] == "ciao" and server.shared_during_chat == [1, 1] and gpu.requests_in_progress == 0


# --------------------------------------------------------------------------- #
# Gate
# --------------------------------------------------------------------------- #

def _gate(backend, restricted: bool, monkeypatch) -> None:
    from engine.agents.loop import remote_gate

    monkeypatch.setattr(remote_gate, "sensitive_categories", lambda context: ["finance"])   # a confidential chat
    services = SimpleNamespace(remote_models=backend, permissions=None, settings=None)
    context = SimpleNamespace(services=services, restricted=restricted, user_id=None, conversation_id="c1")

    async def run():
        remote_gate.bind(context)
        await remote_gate.before_send("qwen3-4b@vllm", URL)
    asyncio.run(run())


def test_gate_network_users_refused_confidential_chats_not_asked(monkeypatch):
    from engine.agents.loop.remote_gate import RemoteModelRefused

    backend = backend_for(FakeVllm())
    _gate(backend, False, monkeypatch)                  # no permission service: an off-machine chat would be refused
    with pytest.raises(RemoteModelRefused):
        _gate(backend, True, monkeypatch)
