"""
The remote endpoints' routes (GET /api/models/remote, PUT / DELETE /api/models/remote/<name>/secret): the secrets go to
the protected file of the secret store, the status says where each one comes from and never shows a value, the model
list carries the provider tag, and the doctor reports each endpoint's reachability and model list.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from engine.core.settings import RemoteModelsSettings
from engine.integrations import remote_model_secrets
from engine.llm.backends.openai_compatible import attach_remote_models

KEY = "sk-remote-route-test-1234"


def test_secrets_status_model_list_and_doctor(isolated_settings, monkeypatch):
    from engine.main import create_app
    from engine.maintenance.doctor_remote import remote_model_checks

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        services = app.state.services
        assert client.get("/api/models/remote").json() == []
        assert client.put("/api/models/remote/work/secret", json={"api_key": KEY}).status_code == 404

        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            if request.headers.get("authorization") != f"Bearer {KEY}":
                return httpx.Response(401, json={"error": {"message": "bad key"}})
            return httpx.Response(200, json={"data": [{"id": "coder-x", "context_length": 65536}]})

        services.settings.remote_models = RemoteModelsSettings(enabled=True, endpoints={"work": {}})
        services.remote_models = attach_remote_models(services, credentials=remote_model_secrets.reader(services.settings),
                                                      transport=httpx.MockTransport(handler))
        answer = client.put("/api/models/remote/work/secret", json={"base_url": "https://api.example.test/v1",
                                                                    "api_key": KEY})
        assert answer.status_code == 200
        secret = Path(services.settings.paths.data_dir) / "secrets" / "remote_model_work"
        assert json.loads(secret.read_text()) == {"base_url": "https://api.example.test/v1", "api_key": KEY}
        if os.name == "posix":
            assert stat.S_IMODE(secret.stat().st_mode) == 0o600

        (row,) = client.get("/api/models/remote").json()
        assert row == {"name": "work", "configured": True, "base_url_source": "file", "api_key_source": "file",
                       "models": ["coder-x@work"], "error": ""}
        assert KEY not in json.dumps(row)

        async def nothing(*args, **kwargs):
            return []

        monkeypatch.setattr(services.ollama, "list_models", nothing)
        listed = {m["name"]: m for m in client.get("/api/models").json()}
        assert listed["coder-x@work"]["provider"] == "openai_compatible"
        assert listed["coder-x@work"]["source"] == "remote" and listed["coder-x@work"]["context_length"] == 65536

        (check,) = asyncio.run(remote_model_checks(services))
        assert check["status"] == "ok" and "1" in check["detail"]
        monkeypatch.setenv("CARLEGID_REMOTE_MODEL_WORK_KEY", "sk-wrong-key-000000")   # the environment wins
        (check,) = asyncio.run(remote_model_checks(services))
        assert check["status"] == "warn" and "API key" in check["detail"]
        assert remote_model_secrets.sources(services.settings, "work")["api_key"] == "env"

        assert client.delete("/api/models/remote/work/secret").status_code == 200 and not secret.exists()
