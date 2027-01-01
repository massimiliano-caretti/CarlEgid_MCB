"""
PUT /api/conversations/order (UNS-19, engine/storage/conversation_store/chat_order.py): the signed-in user's pinned
chats in the order he dragged them to, kept on the server (every device sees it); another account's chats are
skipped; pinning or unpinning a chat from its menu drops its place; a list longer than a sidebar is refused.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def clients(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        token = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        yield local, TestClient(app, client=("192.168.1.50", 50000)), {"Authorization": f"Bearer {token}"}, \
            app.state.services


def _chat(client, services, headers=None, title="Chat"):
    chat = client.post("/api/conversations", json={"title": title}, headers=headers or {}).json()
    services.conversations.add_message(chat["id"], "user", "text")
    return chat["id"]


def _listed(client, headers=None):
    return [(chat["id"], chat["pinned"]) for chat in client.get("/api/conversations", headers=headers or {}).json()]


def test_the_order_is_kept_on_the_server_and_another_accounts_chats_are_skipped(clients):
    local, network, mario, services = clients
    first, second, third = (_chat(local, services, title=f"Chat {n}") for n in range(3))
    theirs = _chat(network, services, mario)
    response = local.put("/api/conversations/order", json={"ids": [first, theirs, third]})
    assert response.status_code == 200 and response.json() == {"placed": [first, third]}
    assert _listed(local) == [(first, True), (third, True), (second, False)]
    assert _listed(network, mario) == [(theirs, False)]                 # untouched
    assert network.put("/api/conversations/order", json={"ids": [theirs]}, headers=mario).json() == {"placed": [theirs]}
    assert _listed(local) == [(first, True), (third, True), (second, False)]


def test_pinning_from_the_menu_puts_the_chat_on_top_and_a_long_list_is_refused(clients):
    local, _network, _mario, services = clients
    first, second, third = (_chat(local, services, title=f"Chat {n}") for n in range(3))
    local.put("/api/conversations/order", json={"ids": [first, second]})
    assert local.patch(f"/api/conversations/{third}", json={"pinned": True}).status_code == 200
    assert [chat_id for chat_id, _ in _listed(local)] == [third, first, second]
    local.patch(f"/api/conversations/{first}", json={"pinned": False})
    assert services.conversations.get_conversation(first)["sort_order"] is None
    local.patch(f"/api/conversations/{first}", json={"pinned": True})          # back on top, not at its old place
    assert [chat_id for chat_id, _ in _listed(local)][:3] == [first, third, second]
    assert local.put("/api/conversations/order", json={"ids": ["x"] * 501}).status_code == 400
