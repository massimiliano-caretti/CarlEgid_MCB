"""
UNS-27 routes, owner only, with fake HTTP (no network) and fake folders:

  /api/models/providers   both off by default; a key goes to the secret store (mode 600) and never comes back; the
                          connection is written into settings.local.yaml and applied at once (the backend attached
                          live), its models listed with the "leaves this computer" mark, the test reads the list again;
                          other accounts never see the provider's models in /api/models
  /api/models/folders     the folders, the tools, MLX "not available here" on this machine, a plan with its token, a
                          conversion refused without consent, with a stale token or with problems; serve writes a
                          llamacpp.local_models entry for a GGUF of a -GGUF folder only
"""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.unit.llm.loaders.test_model_folders import hf_model

KEY = "sk-ant-route-test-123456"


@pytest.fixture()
def client(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as test_client:
        yield test_client, app.state.services


def fake_provider(monkeypatch):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.headers.get("x-api-key") != KEY:
            return httpx.Response(401, json={"type": "error", "error": {"message": "invalid x-api-key"}})
        return httpx.Response(200, json={"data": [{"id": "claude-x", "max_input_tokens": 200000, "max_tokens": 64000}],
                                         "has_more": False})

    from engine.llm.backends.openai_compatible import backend as module

    real = module.make_client
    monkeypatch.setattr(module, "make_client", lambda kind, **options: real(kind, transport=httpx.MockTransport(handler),
                                                                            **{k: v for k, v in options.items()
                                                                               if k != "transport"}))
    return seen


def test_providers_are_off_then_connected_from_the_panel(client, monkeypatch):
    test_client, services = client
    seen = fake_provider(monkeypatch)

    async def nothing(*args, **kwargs):
        return []

    services.ollama.list_models = nothing                                 # no Ollama in the tests
    rows = test_client.get("/api/models/providers").json()
    assert [(row["name"], row["connected"], row["key_source"]) for row in rows] == [
        ("anthropic", False, None), ("openrouter", False, None)]
    assert services.remote_models is None and not seen

    answer = test_client.put("/api/models/providers/anthropic", json={"api_key": KEY, "connected": True})
    assert answer.status_code == 200, answer.text
    row = answer.json()
    assert row["connected"] and row["key_source"] == "file" and row["models"] == ["claude-x@anthropic"]
    assert row["leaves_computer"] and KEY not in answer.text
    secret = Path(services.settings.paths.data_dir) / "secrets" / "remote_model_anthropic"
    assert json.loads(secret.read_text()) == {"api_key": KEY}
    if os.name == "posix":
        assert stat.S_IMODE(secret.stat().st_mode) == 0o600
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path

    assert "anthropic: true" in local_config_path(config_file()).read_text()
    assert services.remote_models is not None and services.residency.remote is services.remote_models

    test = test_client.post("/api/models/providers/anthropic/test").json()
    assert test["ok"] and test["models"] == 1
    listed = {m["name"]: m for m in test_client.get("/api/models").json()}
    assert listed["claude-x@anthropic"]["source"] == "remote" and listed["claude-x@anthropic"]["context_length"] == 200000

    from engine.api.routes.system.models import _for
    from engine.security.auth.access_policy import Access

    other = Access(user={"id": "u2", "role": "user"}, local=True)
    assert not [m for m in _for(other, services, list(listed.values())) if m["name"].endswith("@anthropic")]

    assert test_client.delete("/api/models/providers/anthropic/key").json() == {"ok": True}
    assert not secret.exists()
    off = test_client.put("/api/models/providers/anthropic", json={"connected": False}).json()
    assert not off["connected"] and "claude-x@anthropic" not in {m["name"] for m in test_client.get("/api/models").json()}
    assert test_client.put("/api/models/providers/nobody", json={}).status_code == 404
    assert all(KEY not in str(request.headers.get("authorization")) for request in seen)


def test_routes_are_owner_only(client):
    test_client, _ = client
    from engine.main import create_app

    with TestClient(create_app(), client=("203.0.113.9", 50000)) as remote:
        for path in ("/api/models/providers", "/api/models/folders"):
            assert remote.get(path).status_code in (401, 403)
    assert test_client.get("/api/models/folders").status_code == 200


def test_folders_plan_consent_and_serve(client):
    test_client, services = client
    models_dir = Path(services.settings.paths.models_dir)
    hf_model(models_dir, "Tiny-Llama")
    view = test_client.get("/api/models/folders").json()
    (folder,) = [row for row in view["folders"] if row["name"] == "Tiny-Llama"]
    assert folder["chat"] and folder["parameters"] == 1_001_100 and folder["problem"] is None
    if sys.platform != "darwin":
        assert not view["mlx"]["available"] and view["mlx"]["reason"]["key"] == (
            "Not available here: MLX runs only on macOS with Apple silicon")
    assert view["listed_in_menu"] is False and view["default_type"] == "q8_0"
    assert "ollama" in view["types"] and "q8_0" in view["types"]["gguf"]

    plan = test_client.get("/api/models/folders/plan", params={"folder": "Tiny-Llama", "route": "gguf",
                                                               "type": "q8_0"}).json()
    assert plan["outputs"] == [str(models_dir / "Tiny-Llama-GGUF" / "Tiny-Llama-q8_0.gguf")] and plan["token"]
    body = {"folder": "Tiny-Llama", "route": "gguf", "type": "q8_0", "token": plan["token"]}
    assert test_client.post("/api/models/folders/convert", json=body).status_code == 400       # no consent
    stale = test_client.post("/api/models/folders/convert", json={**body, "consent": True, "token": "x"})
    assert stale.status_code == 409
    if plan["problems"]:                                                  # no converter on this machine: refused
        assert test_client.post("/api/models/folders/convert", json={**body, "consent": True}).status_code == 409
    assert test_client.get("/api/models/folders/plan", params={"folder": "nope"}).status_code == 404
    assert test_client.post("/api/models/folders/jobs/none/stop").status_code == 404

    out = models_dir / "Tiny-Llama-GGUF"
    out.mkdir()
    gguf = out / "Tiny-Llama-q8_0.gguf"
    gguf.write_bytes(b"GGUF" + b"\0" * 64)
    served = test_client.post("/api/models/folders/serve", json={"gguf": str(gguf)})
    assert served.status_code == 200 and served.json()["name"] == "tiny-llama-q8_0"
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path
    import yaml

    local = yaml.safe_load(local_config_path(config_file()).read_text())
    assert local["llamacpp"]["local_models"]["tiny-llama-q8_0"] == {"gguf": str(gguf.resolve())}
    stray = models_dir / "elsewhere.gguf"
    stray.write_bytes(b"GGUF")
    assert test_client.post("/api/models/folders/serve", json={"gguf": str(stray)}).status_code == 400
