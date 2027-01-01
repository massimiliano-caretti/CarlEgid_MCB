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


def test_no_route_ends_in_an_internal_error_when_ollama_is_off(isolated_settings, monkeypatch):
    """Found by a sweep of every page with Ollama off: the llama.cpp panel and the clients' configurations do not
    depend on it (they still show), the arena's catalogue does (the same clear 503 as the model list)."""
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000), raise_server_exceptions=False) as client:
        services = app.state.services
        address = services.settings.ollama.base_url.rstrip("/")

        def failing(url):
            async def down(*args, **kwargs):
                raise httpx.ConnectError("All connection attempts failed", request=httpx.Request("GET", url))
            return down

        for name in ("list_models", "refresh", "get"):
            monkeypatch.setattr(services.models, name, failing(f"{address}/api/tags"))
        assert client.get("/api/llamacpp").status_code in (200, 404)          # 404: no such backend in this build
        configs = client.get("/api/system/client-configs?model=carlegid")
        assert configs.status_code == 200 and configs.json()["context_window"] is None
        arena = client.get("/api/model-arena/catalog")
        assert arena.status_code == 503 and arena.json()["detail"] == f"Ollama does not answer at {address}"
        assert arena.json()["error"]["code"] == "unavailable"

        # another program that does not answer is never reported as Ollama
        monkeypatch.setattr(services.models, "list_models", failing("http://127.0.0.1:1/elsewhere"))
        assert client.get("/api/model-arena/catalog").status_code == 500
