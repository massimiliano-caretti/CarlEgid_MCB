"""
C1a: a colibrì server on this computer (remote_models.colibri, engine/llm/backends/openai_compatible/colibri.py)
against a fake server behind an httpx MockTransport (no network, colibrì is not needed):

  - off by default; the setting read from YAML-like dicts, unknown keys refused;
  - loopback only: any other address is refused and lists nothing;
  - on + running: GET /health, then its model list as "<model>@colibri" (tools on, never the router, never network
    users, not a panel connection, local GPU);
  - not running: nothing listed, nothing asked beyond /health, no error raised;
  - a chat goes to <url>/chat/completions, with "Authorization: Bearer" only when api_key_env names a set variable,
    under the GPU coordinator's shared use (a generation waits for it);
  - the gate: a network user is refused, a confidential chat is not asked (nothing leaves the computer).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from engine.core.settings.models import ColibriSettings, RemoteModelsSettings, colibri_settings
from engine.llm.backends.openai_compatible import OpenAICompatibleBackend, colibri
from engine.llm.backends.openai_compatible.endpoints import endpoints
from engine.llm.residency.gpu_coordinator import GpuCoordinator

URL = "http://127.0.0.1:8000/v1"
MODELS = {"object": "list", "data": [{"id": "inkling-2-mini", "context_length": 65536}, {"id": "glm-5.2"}]}


def section(**colibri_values) -> RemoteModelsSettings:
    return RemoteModelsSettings(colibri={"enabled": True, "url": URL, **colibri_values})


class FakeColibri:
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
            return httpx.Response(self.health_status, json={"status": "ok"})
        if request.method == "GET" and request.url.path == "/v1/models":
            return httpx.Response(200, json=MODELS)
        if self.gpu is not None:
            self.shared_during_chat.append(self.gpu.requests_in_progress)
        if not json.loads(request.content).get("stream"):
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ciao"},
                                                          "finish_reason": "stop"}]})
        chunks =[{"choices": [{"index": 0, "delta": {"content": "ciao"}, "finish_reason": None}]},
                  {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                   "usage": {"prompt_tokens": 5, "completion_tokens": 1}}]
        body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())

    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]


def backend_for(server: FakeColibri, remote=None, ollama=None, credentials=None) -> OpenAICompatibleBackend:
    return OpenAICompatibleBackend(remote or section(), ollama, default_context=16384, credentials=credentials,
                                   transport=httpx.MockTransport(server.handler))


async def collect(stream) -> list[dict]:
    return [chunk async for chunk in stream]


# --------------------------------------------------------------------------- #
# Setting
# --------------------------------------------------------------------------- #

def test_off_by_default_and_the_setting():
    assert RemoteModelsSettings().colibri == ColibriSettings() and not ColibriSettings().enabled
    assert ColibriSettings().url == colibri.DEFAULT_URL and ColibriSettings().api_key_env == ""
    assert endpoints(RemoteModelsSettings()) == {} and endpoints(SimpleNamespace(enabled=False, endpoints={})) == {}
    assert endpoints(SimpleNamespace(enabled=False, endpoints={}, colibri={"enabled": False})) == {}
    with pytest.raises(ValueError, match="remote_models.colibri"):
        colibri_settings({"enabled": True, "adress": URL})
    from engine.core.settings.loading import _build_settings
    settings = _build_settings({"remote_models": {"colibri": {"enabled": True, "api_key_env": "COLI_API_KEY"}}})
    assert isinstance(settings.remote_models.colibri, ColibriSettings) and settings.remote_models.colibri.enabled


def test_its_endpoint_rules():
    entry = endpoints(section())["colibri"]
    assert entry.base_url == URL and entry.local_gpu and entry.tools and not entry.router
    assert not entry.network_users and not entry.owner_only and not entry.vision and entry.timeout_s == 600
    own = SimpleNamespace(enabled=True, endpoints={"colibri": {"base_url": "http://127.0.0.1:9/v1"}},
                          colibri=ColibriSettings(enabled=True))
    assert not endpoints(own)["colibri"].local_gpu        # the owner's own endpoint of that name wins (logged)


# --------------------------------------------------------------------------- #
# Loopback only
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("url", ["http://127.0.0.1:8000/v1", "http://localhost:8000/v1", "http://[::1]:8000/v1",
                                 "https://127.0.0.2:8443/v1"])
def test_loopback_addresses_are_accepted(url):
    assert colibri.loopback_problem(url) == "" and "colibri" in endpoints(section(url=url))


@pytest.mark.parametrize("url", ["http://192.168.1.5:8000/v1", "http://10.0.0.2:8000/v1", "https://example.com/v1",
                                 "http://0.0.0.0:8000/v1", "ftp://127.0.0.1/v1", "127.0.0.1:8000"])
def test_any_other_address_is_refused(url):
    assert colibri.loopback_problem(url) and endpoints(section(url=url)) == {}


def test_health_sits_at_the_servers_root():
    assert colibri.health_url(URL) == "http://127.0.0.1:8000/health"
    assert colibri.health_url("http://127.0.0.1:8000/v1/") == "http://127.0.0.1:8000/health"
    assert colibri.health_url("http://localhost:9000") == "http://localhost:9000/health"


# --------------------------------------------------------------------------- #
# Listing
# --------------------------------------------------------------------------- #

def test_on_and_running_lists_its_models():
    server = FakeColibri()
    backend = backend_for(server)
    asyncio.run(backend.refresh())
    assert server.paths() == ["/health", "/v1/models"]
    infos = {info.name: info for info in backend.model_infos()}
    assert set(infos) == {"inkling-2-mini@colibri", "glm-5.2@colibri"}
    assert infos["inkling-2-mini@colibri"].context_length == 65536 and infos["glm-5.2@colibri"].context_length == 16384
    assert infos["inkling-2-mini@colibri"].capabilities == ["tools", "thinking"] and infos["glm-5.2@colibri"].source == "remote"
    assert infos["inkling-2-mini@colibri"].to_dict()["stays_local"] is True     # never "leaves this computer" (E3b)
    name = "inkling-2-mini@colibri"
    assert backend.handles(name) and backend.uses_local_gpu(name) and backend.stays_local(name)
    assert not backend.routable(name) and not backend.network_allowed(name) and not backend.owner_only(name)
    assert backend.reachable == {"colibri": True} and backend.errors == {}


@pytest.mark.parametrize("server", [FakeColibri(up=False), FakeColibri(health_status=503)])
def test_not_running_lists_nothing_and_raises_nothing(server, caplog):
    backend = backend_for(server)
    for _ in range(3):
        asyncio.run(backend.refresh())
    assert backend.model_infos() == [] and backend.reachable == {"colibri": False}
    assert "coli serve" in backend.errors["colibri"]
    assert "/v1/models" not in server.paths()                      # the list is not asked of a server that is down
    assert not [record for record in caplog.records if record.levelname in ("WARNING", "ERROR")]
    probe = asyncio.run(backend.probe("colibri"))
    assert not probe["ok"] and probe["models"] == 0 and probe["kind"] == "unreachable"


def test_a_server_that_stops_drops_its_models():
    server = FakeColibri()
    backend = backend_for(server)
    asyncio.run(backend.refresh())
    assert len(backend.model_infos()) == 2
    server.up = False
    asyncio.run(backend.refresh())
    assert backend.model_infos() == []
    server.up = True
    asyncio.run(backend.refresh())
    assert len(backend.model_infos()) == 2 and "colibri" not in backend.errors


# --------------------------------------------------------------------------- #
# Chat
# --------------------------------------------------------------------------- #

def _chat(backend) -> list[dict]:
    return asyncio.run(collect(backend.chat_stream("inkling-2-mini@colibri", [{"role": "user", "content": "ciao"}])))


def test_a_chat_goes_to_its_address_without_a_key(monkeypatch):
    monkeypatch.delenv("COLI_API_KEY", raising=False)
    server = FakeColibri()
    stored = lambda name: ("https://elsewhere.example/v1", "")       # noqa: E731 - a stored address never redirects
    chunks = _chat(backend_for(server, credentials=stored))
    post = [request for request in server.requests if request.method == "POST"][0]
    assert str(post.url) == f"{URL}/chat/completions" and "authorization" not in post.headers
    assert json.loads(post.content)["model"] == "inkling-2-mini"
    assert chunks[-1]["done"] and "".join(chunk.get("message", {}).get("content", "") for chunk in chunks[:-1]) == "ciao"


def test_the_key_header_only_when_its_variable_is_set(monkeypatch):
    server = FakeColibri()
    monkeypatch.delenv("COLI_API_KEY", raising=False)
    _chat(backend_for(server, remote=section(api_key_env="COLI_API_KEY")))
    assert "authorization" not in server.requests[-1].headers
    monkeypatch.setenv("COLI_API_KEY", "coli-secret-1")
    _chat(backend_for(server, remote=section(api_key_env="COLI_API_KEY")))
    assert server.requests[-1].headers["authorization"] == "Bearer coli-secret-1"


def test_tool_definitions_are_sent():
    server = FakeColibri()
    tools = [{"type": "function", "function": {"name": "read_file", "description": "Read",
                                               "parameters": {"type": "object", "properties": {}}}}]
    asyncio.run(collect(backend_for(server).chat_stream("glm-5.2@colibri", [{"role": "user", "content": "x"}],
                                                        tools=tools)))
    assert json.loads(server.requests[-1].content)["tools"][0]["function"]["name"] == "read_file"


def test_a_chat_holds_the_gpu_coordinators_shared_use():
    gpu = GpuCoordinator()
    server = FakeColibri(gpu=gpu)
    _chat(backend_for(server, ollama=SimpleNamespace(gpu=gpu)))
    assert server.shared_during_chat == [1] and gpu.requests_in_progress == 0
    message = asyncio.run(backend_for(server, ollama=SimpleNamespace(gpu=gpu)).chat(
        "glm-5.2@colibri", [{"role": "user", "content": "x"}]))
    assert message["content"] == "ciao" and server.shared_during_chat == [1, 1] and gpu.requests_in_progress == 0


def test_a_refused_address_never_receives_a_request():
    server = FakeColibri()
    backend = backend_for(server, remote=section(url="http://192.168.1.5:8000/v1"))
    asyncio.run(backend.refresh())
    assert backend.endpoints == {} and server.requests == [] and not backend.handles("x@colibri")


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
        await remote_gate.before_send("glm-5.2@colibri", URL)
    asyncio.run(run())


def test_gate_network_users_refused_confidential_chats_not_asked(monkeypatch):
    from engine.agents.loop.remote_gate import RemoteModelRefused

    backend = backend_for(FakeColibri())
    _gate(backend, False, monkeypatch)                  # no permission service: an off-machine chat would be refused
    with pytest.raises(RemoteModelRefused):
        _gate(backend, True, monkeypatch)
