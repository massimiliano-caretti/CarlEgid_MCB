"""
I24: ready-to-paste client configurations (engine/integrations/client_configs.py, Settings > Integrations) and the
"Test connection" probe: the key is masked unless the owner reveals it, the probe asks /v1/models as a client would.
"""

from __future__ import annotations

import json

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from engine.integrations import client_configs as cc
from tests.support.network_guard import refused_port, refused_url

LOCAL = ("127.0.0.1", 50000)
KEY = "sk-carlegid-0123456789abcdef"


@pytest.fixture()
def app_client(isolated_settings, monkeypatch):
    from engine.api.routes.system import health as routes_health
    from engine.main import create_app

    app = create_app()
    # the probe reaches the app in-process (no listening server is needed): same routes, same key check
    monkeypatch.setattr(routes_health, "PROBE_TRANSPORT", httpx.ASGITransport(app=app, client=LOCAL))
    with TestClient(app, client=LOCAL) as local:
        async def models():
            return [{"name": "qwen3-coder:30b", "details": {}}]
        local.app.state.services.ollama.list_models = models
        yield local


def _by_id(report):
    return {client["id"]: client for client in report["clients"]}


def test_every_client_is_configured_and_parses(app_client):
    report = app_client.get("/api/system/client-configs", params={"model": "qwen3-coder:30b"}).json()
    clients = _by_id(report)
    assert set(clients) == {"continue", "cline", "opencode", "codex", "aider", "claude_code", "zed", "jetbrains"}
    base = report["base_url"]
    assert base == "http://127.0.0.1:8770" and report["key_set"] is False
    continue_cfg = yaml.safe_load(clients["continue"]["text"])["models"][0]
    assert continue_cfg == {"name": "CarlEgid (qwen3-coder:30b)", "provider": "openai", "model": "qwen3-coder:30b",
                            "apiBase": f"{base}/v1", "apiKey": "local"}
    opencode = json.loads(clients["opencode"]["text"])["provider"]["carlegid"]
    assert opencode["options"] == {"baseURL": f"{base}/v1", "apiKey": "local"} and "qwen3-coder:30b" in opencode["models"]
    aider = yaml.safe_load(clients["aider"]["text"])
    assert aider == {"openai-api-base": f"{base}/v1", "openai-api-key": "local", "model": "openai/qwen3-coder:30b"}
    assert 'wire_api = "responses"' in clients["codex"]["text"] and "env_key" not in clients["codex"]["text"]
    assert f"ANTHROPIC_BASE_URL={base}" in clients["claude_code"]["text"]
    zed = json.loads(clients["zed"]["text"])["agent_servers"]["CarlEgid"]
    jetbrains = json.loads(clients["jetbrains"]["text"])["agent_servers"]["CarlEgid"]
    assert zed["args"][-1] == "acp" and jetbrains["args"][-1] == "acp" and zed["command"] == jetbrains["command"]
    # default model: the CarlEgid agent
    assert _by_id(app_client.get("/api/system/client-configs").json())["cline"]["text"].endswith("Model ID: carlegid\n")


def test_key_is_masked_unless_revealed(app_client):
    app_client.app.state.services.settings.integrations.setdefault("openai_api", {})["api_key"] = KEY
    masked = app_client.get("/api/system/client-configs").json()
    assert KEY not in json.dumps(masked)
    assert masked["key_set"] is True and masked["key_masked"].endswith("cdef") and masked["revealed"] is False
    assert 'env_key = "CARLEGID_API_KEY"' in _by_id(masked)["codex"]["text"]
    revealed = app_client.get("/api/system/client-configs", params={"reveal": "true"}).json()
    assert revealed["revealed"] is True
    assert all(KEY in client["text"] for client in revealed["clients"] if client["id"] not in ("zed", "jetbrains"))


def test_probe_reports_reachable_key_and_model(app_client):
    settings = app_client.app.state.services.settings
    ok = app_client.post("/api/system/client-configs/test", json={"model": "qwen3-coder:30b"}).json()
    assert ok["ok"] is True and ok["status"] == 200 and ok["model_found"] is True
    missing = app_client.post("/api/system/client-configs/test", json={"model": "not-installed:1b"}).json()
    assert missing["ok"] is False and missing["status"] == 200 and "not listed" in missing["detail"]
    agent = app_client.post("/api/system/client-configs/test", json={}).json()
    assert agent["model"] == "carlegid" and agent["ok"] is True
    # with a key the probe sends it (and a wrong one is refused by the same check the clients meet)
    settings.integrations.setdefault("openai_api", {})["api_key"] = KEY
    assert app_client.post("/api/system/client-configs/test", json={"model": "carlegid"}).json()["ok"] is True
    # a client with a stale key is refused by the same check: the probe reports the 401
    import asyncio
    from types import SimpleNamespace

    from engine.api.routes.system import health as routes_health

    stale = SimpleNamespace(integrations={"openai_api": {"api_key": "stale"}}, server=settings.server)
    refused = asyncio.run(cc.probe(stale, "carlegid", transport=routes_health.PROBE_TRANSPORT))
    assert refused["ok"] is False and refused["status"] == 401


def test_probe_unreachable_engine():
    import asyncio

    class Settings:
        integrations = {"openai_api": {}}

        class server:
            tls_enabled = False
            engine_port = refused_port()

    result = asyncio.run(cc.probe(Settings(), "carlegid"))
    assert result["ok"] is False and result["status"] == 0 and result["url"] == f"{refused_url()}/v1/models"


def test_mask_key():
    assert cc.mask_key("") == "" and cc.mask_key("short") == "••••••••" and cc.mask_key(KEY).endswith("cdef")
    assert "0123" not in cc.mask_key(KEY)


def test_acp_command_without_the_launcher(monkeypatch, tmp_path):
    monkeypatch.setattr(cc.shutil, "which", lambda name: None)
    monkeypatch.setattr(cc.Path, "home", lambda: tmp_path)
    command = cc.acp_command()
    assert command["installed"] is False and command["args"] == ["-m", "carlegid_cli", "acp"]
    assert command["env"]["PYTHONPATH"].endswith("integrations/cli")
