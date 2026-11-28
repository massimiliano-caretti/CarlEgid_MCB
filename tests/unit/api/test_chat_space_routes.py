"""
The chat spaces' switch off (storage.chat_spaces false, CarlEgid's setting): the conversation objects stay as before,
an "interlocutor" in a new chat's body is ignored and no chat space is recorded.
"""

from __future__ import annotations

from fastapi.testclient import TestClient


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


def test_with_the_switch_off_the_objects_are_as_before(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        assert client.get("/api/interlocutors").status_code == 404           # the person-only route is gone
        made = _ok(client.post("/api/conversations", json={"title": "code", "interlocutor": "carlegid"}))
        assert "interlocutor" not in made and "user_label" not in made
        assert not client.app.state.services.database.query("SELECT 1 FROM chat_spaces")
