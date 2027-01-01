"""
DELETE /api/conversations/{id}/messages/{message_id} (engine/api/routes/chat/conversations.py): the owner deletes one
message (an answer with its whole turn), 409 while the chat answers, 404 for an unknown message and for the chat of
another account (a network user).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.unit.storage.test_delete_message import chat_with_tool_turn, visible_ids


@pytest.fixture()
def clients(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        token = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        yield local, TestClient(app, client=("192.168.1.50", 50000)), {"Authorization": f"Bearer {token}"}, \
            app.state.services


def test_delete_message_route(clients, monkeypatch):
    from engine.agents.chat.runner import ChatRunner

    local, network, mario, services = clients
    chat_id, messages = chat_with_tool_turn(services.conversations)
    url = f"/api/conversations/{chat_id}/messages"

    assert network.delete(f"{url}/{messages[4]['id']}", headers=mario).status_code == 404    # another account's chat
    assert local.delete(f"{url}/missing").status_code == 404

    with monkeypatch.context() as patch:
        patch.setattr(ChatRunner, "is_busy", lambda self, conversation_id: True)
        assert local.delete(f"{url}/{messages[4]['id']}").status_code == 409

    response = local.delete(f"{url}/{messages[2]['id']}")
    assert response.status_code == 200
    assert response.json() == {"deleted": [messages[1]["id"], messages[2]["id"], messages[3]["id"]]}
    assert visible_ids(services.conversations, chat_id) == [messages[0]["id"], messages[4]["id"], messages[5]["id"]]
