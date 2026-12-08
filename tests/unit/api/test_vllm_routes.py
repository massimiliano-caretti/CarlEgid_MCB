"""
The vLLM routes, owner only (/api/models/providers/vllm), with a fake vLLM server (httpx MockTransport, no network, no
GPU): off by default and nothing asked; switched on from the panel it is written into settings.local.yaml, attached
live, its health and models read; a server that is down shows "not running" and lists nothing; an address that is not
loopback is refused before anything is written; colibrì's switch is left alone.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

PATH = "/api/models/providers/vllm"


@pytest.fixture()
def client(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as test_client:
        yield test_client, app.state.services


def fake_vllm(monkeypatch, state: dict) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if not state["up"]:
            raise httpx.ConnectError("connection refused", request=request)
        if request.url.path == "/health":
            return httpx.Response(200)
        return httpx.Response(200, json={"data": [{"id": "qwen3-4b", "max_model_len": 8192}]})

    from engine.llm.backends.openai_compatible import backend as module

    real = module.make_client
    monkeypatch.setattr(module, "make_client", lambda kind, **options: real(kind, transport=httpx.MockTransport(handler),
                                                                            **{k: v for k, v in options.items()
                                                                               if k != "transport"}))
    return seen


def test_off_then_on_from_the_panel(client, monkeypatch):
    test_client, services = client
    state = {"up": True}
    seen = fake_vllm(monkeypatch, state)

    async def nothing(*args, **kwargs):
        return []

    services.ollama.list_models = nothing                                 # no Ollama in the tests
    row = test_client.get(PATH).json()
    assert row["name"] == "vllm" and row["label"] == "vLLM"
    assert not row["enabled"] and row["reachable"] is None and row["url"] == "http://127.0.0.1:8787/v1"
    assert row["refused"] == "" and row["models"] == [] and not seen and services.remote_models is None

    answer = test_client.put(PATH, json={"enabled": True})
    assert answer.status_code == 200, answer.text
    row = answer.json()
    assert row["enabled"] and row["reachable"] and row["models"] == ["qwen3-4b@vllm"] and row["error"] == ""
    assert {request.url.host for request in seen} == {"127.0.0.1"}
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path

    import yaml

    written = yaml.safe_load(local_config_path(config_file()).read_text())
    assert written["remote_models"]["vllm"] == {"enabled": True} and "colibri" not in written["remote_models"]
    assert services.remote_models is not None and services.residency.remote is services.remote_models
    listed = {m["name"]: m for m in test_client.get("/api/models").json()}
    assert listed["qwen3-4b@vllm"]["source"] == "remote"
    assert not test_client.get("/api/models/providers/colibri").json()["enabled"]

    state["up"] = False
    down = test_client.get(PATH).json()
    assert down["enabled"] and down["reachable"] is False and down["models"] == [] and "vllm serve" in down["error"]

    off = test_client.put(PATH, json={"enabled": False}).json()
    assert not off["enabled"] and "qwen3-4b@vllm" not in {m["name"] for m in test_client.get("/api/models").json()}


def test_a_non_loopback_address_is_refused(client, monkeypatch):
    test_client, services = client
    seen = fake_vllm(monkeypatch, {"up": True})
    services.settings.remote_models.vllm.url = "http://192.168.1.5:8787/v1"
    row = test_client.get(PATH).json()
    assert row["refused"] and not row["enabled"]
    answer = test_client.put(PATH, json={"enabled": True})
    assert answer.status_code == 409 and "remote_models.vllm.url" in answer.text
    assert not services.settings.remote_models.vllm.enabled and not seen


def test_owner_only(client):
    from engine.main import create_app

    with TestClient(create_app(), client=("203.0.113.9", 50000)) as remote:
        assert remote.get(PATH).status_code in (401, 403)
        assert remote.put(PATH, json={"enabled": True}).status_code in (401, 403)
