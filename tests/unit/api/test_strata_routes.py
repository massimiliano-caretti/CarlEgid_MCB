"""
The Strata routes, owner only (/api/models/providers/strata), with a fake Strata server (httpx MockTransport, no
network, no GPU, nothing on port 8797): off by default and nothing asked; switched on from the panel it is written
into settings.local.yaml, attached live, its health and model read; a server that is down shows "not running" and
lists nothing; an address that is not loopback is refused before anything is written; colibrì's and vLLM's switches
are left alone.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

PATH = "/api/models/providers/strata"
MODEL = "inkling-2-mini-sq-10"


@pytest.fixture()
def client(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as test_client:
        yield test_client, app.state.services


def fake_strata(monkeypatch, state: dict) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if not state["up"]:
            raise httpx.ConnectError("connection refused", request=request)
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "loaded": False})
        return httpx.Response(200, json={"object": "list", "data": [{"id": MODEL, "context_length": 131072}]})

    from engine.llm.backends.openai_compatible import backend as module

    real = module.make_client

    def make_client(kind, **options):
        options.pop("transport", None)
        return real(kind, transport=httpx.MockTransport(handler), **options)

    monkeypatch.setattr(module, "make_client", make_client)
    return seen


def test_off_then_on_from_the_panel(client, monkeypatch):
    test_client, services = client
    state = {"up": True}
    seen = fake_strata(monkeypatch, state)

    async def nothing(*args, **kwargs):
        return []

    services.ollama.list_models = nothing                                 # no Ollama in the tests
    row = test_client.get(PATH).json()
    assert row["name"] == "strata" and row["label"] == "Strata"
    assert not row["enabled"] and row["reachable"] is None and row["url"] == "http://127.0.0.1:8797/v1"
    assert row["refused"] == "" and row["models"] == [] and not seen and services.remote_models is None

    answer = test_client.put(PATH, json={"enabled": True})
    assert answer.status_code == 200, answer.text
    row = answer.json()
    assert row["enabled"] and row["reachable"] and row["models"] == [f"{MODEL}@strata"] and row["error"] == ""
    assert {(request.url.host, request.url.port) for request in seen} == {("127.0.0.1", 8797)}
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path

    import yaml

    written = yaml.safe_load(local_config_path(config_file()).read_text())
    assert written["remote_models"]["strata"] == {"enabled": True}
    assert "colibri" not in written["remote_models"] and "vllm" not in written["remote_models"]
    assert services.remote_models is not None and services.residency.remote is services.remote_models
    listed = {m["name"]: m for m in test_client.get("/api/models").json()}
    assert listed[f"{MODEL}@strata"]["source"] == "remote"
    assert not test_client.get("/api/models/providers/vllm").json()["enabled"]

    state["up"] = False
    down = test_client.get(PATH).json()
    assert down["enabled"] and down["reachable"] is False and down["models"] == [] and "strata serve" in down["error"]

    off = test_client.put(PATH, json={"enabled": False}).json()
    assert not off["enabled"] and f"{MODEL}@strata" not in {m["name"] for m in test_client.get("/api/models").json()}


def test_a_non_loopback_address_is_refused(client, monkeypatch):
    test_client, services = client
    seen = fake_strata(monkeypatch, {"up": True})
    services.settings.remote_models.strata.url = "http://192.168.1.5:8797/v1"
    row = test_client.get(PATH).json()
    assert row["refused"] and not row["enabled"]
    answer = test_client.put(PATH, json={"enabled": True})
    assert answer.status_code == 409 and "remote_models.strata.url" in answer.text
    assert not services.settings.remote_models.strata.enabled and not seen


def test_owner_only(client):
    from engine.main import create_app

    with TestClient(create_app(), client=("203.0.113.9", 50000)) as remote:
        assert remote.get(PATH).status_code in (401, 403)
        assert remote.put(PATH, json={"enabled": True}).status_code in (401, 403)
