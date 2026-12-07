"""
The app-wide chat-space dependency (engine/api/chat_space_scope.py) runs for the WebSocket routes too: with a Request
parameter every WebSocket handshake failed with a 500 (T19's first use: the wake word never connected).
"""

from __future__ import annotations

from types import SimpleNamespace

from fastapi import Depends, FastAPI, WebSocket
from fastapi.testclient import TestClient

from engine.api.chat_space_scope import enter_request_space


def _app() -> FastAPI:
    app = FastAPI(dependencies=[Depends(enter_request_space)])
    app.state.services = SimpleNamespace(database=None)          # no router: nothing is looked up

    @app.get("/api/conversations/{conversation_id}")
    async def conversation(conversation_id: str):
        return {"id": conversation_id}

    @app.websocket("/api/speech/wake")
    async def wake(websocket: WebSocket):
        await websocket.accept()
        await websocket.send_json({"event": "ready"})
        await websocket.close()

    return app


def test_a_websocket_route_connects_under_the_app_wide_dependency():
    with TestClient(_app()) as client, client.websocket_connect("/api/speech/wake") as socket:
        assert socket.receive_json() == {"event": "ready"}


def test_an_http_route_still_runs_it():
    with TestClient(_app()) as client:
        assert client.get("/api/conversations/abc").json() == {"id": "abc"}
