"""
GET /api/models (and POST /api/models/refresh) with Ollama off or unreachable: a clear 503 "Ollama does not answer
at <url>" with the error body, not an unhandled error (which reached the browser without its CORS headers: the
interface could only say "Failed to fetch"). Found by the I217 M2 g staging check of a minimal profile.
"""

from __future__ import annotations

import httpx
from fastapi.testclient import TestClient


def test_models_with_ollama_unreachable_answer_503(isolated_settings, monkeypatch):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        async def down(*args, **kwargs):
            raise httpx.ConnectError("All connection attempts failed")

        services = app.state.services
        monkeypatch.setattr(services.models, "list_models", down)
        monkeypatch.setattr(services.models, "refresh", down)
        for answer in (client.get("/api/models"), client.post("/api/models/refresh")):
            assert answer.status_code == 503
            assert answer.json()["detail"].startswith("Ollama does not answer at ")
            assert answer.json()["error"]["message"]
