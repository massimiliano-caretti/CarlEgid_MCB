"""
I27: shared links with options (engine/storage/share_store.py, engine/api/routes/integrations/shared.py, the share routes of
engine/api/routes/chat/conversations.py): expiry, no attachments, no source documents, view count, the user's list with
revoke; the links created before (old schema) stay permanent and complete.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from engine.storage.database import Database
from engine.storage.share_store import ShareStore, public_view

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)


@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL):
        yield application


def register(client, username):
    body = client.post("/api/auth/register", json={"username": username, "password": "segreta123-test-passphrase"}).json()
    return body["user"], {"Authorization": f"Bearer {body['token']}"}


def future(days=3):
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat(timespec="seconds")


def chat_with_files(app, headers=None):
    client = TestClient(app, client=LOCAL)
    chat = client.post("/api/conversations", json={}, headers=headers or {}).json()
    store = app.state.services.conversations
    store.add_message(chat["id"], "user", "Summarise the contract")
    store.add_message(chat["id"], "assistant", "It lasts two years [1].", attachments=[
        {"id": "f1", "name": "contract.pdf", "path": "contract.pdf", "mime_type": "application/pdf"},
        {"id": "s1", "kind": "sources", "name": "sources", "items": [{"title": "contract.pdf"}]},
        {"id": "e1", "kind": "evidence", "name": "evidence", "searches": []},
        {"id": "c1", "kind": "choices", "name": "choices"}])
    return chat


def kinds(view):
    return [a.get("kind") or a["name"] for message in view["messages"] for a in message["attachments"]]


def test_old_links_survive_the_migration_permanent_and_complete(tmp_path):
    path = tmp_path / "old.db"
    connection = sqlite3.connect(path)
    connection.executescript("""
        CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT 'New chat', created_at TEXT NOT NULL,
                                    updated_at TEXT NOT NULL);
        CREATE TABLE shared_links (token TEXT PRIMARY KEY, conversation_id TEXT NOT NULL UNIQUE, user_id TEXT,
                                   created_at TEXT NOT NULL);
        INSERT INTO conversations (id, title, created_at, updated_at) VALUES ('c1', 'Old', '2026-01-01', '2026-01-01');
        INSERT INTO shared_links VALUES ('oldtoken_1234567890', 'c1', NULL, '2026-01-01T00:00:00+00:00');""")
    connection.commit()
    connection.close()
    database = Database(path)
    try:
        shares = ShareStore(database)
        link = shares.find("oldtoken_1234567890")
        assert link["expires_at"] is None and not link["expired"] and link["views"] == 0
        assert not link["exclude_attachments"] and not link["exclude_sources"]
        assert shares.conversation_id("oldtoken_1234567890") == "c1"
    finally:
        database.close()


def test_without_options_the_link_is_as_before(app):
    local, lan = TestClient(app, client=LOCAL), TestClient(app, client=LAN)
    chat = chat_with_files(app)
    created = local.post(f"/api/conversations/{chat['id']}/share").json()
    assert created["link"]["expires_at"] is None
    view = lan.get(f"/api/shared/{created['token']}").json()
    assert kinds(view) == ["contract.pdf", "sources", "evidence"]                  # interactive cards still hidden


def test_exclusions_expiry_and_views(app):
    services = app.state.services
    local, lan = TestClient(app, client=LOCAL), TestClient(app, client=LAN)
    chat = chat_with_files(app)
    url = f"/api/conversations/{chat['id']}/share"
    token = local.post(url, json={"exclude_attachments": True}).json()["token"]
    assert kinds(lan.get(f"/api/shared/{token}").json()) == ["sources", "evidence"]
    assert local.post(url, json={"exclude_sources": True}).json()["token"] == token          # same link, new options
    assert kinds(lan.get(f"/api/shared/{token}").json()) == ["contract.pdf"]
    both = local.post(url, json={"exclude_sources": True, "exclude_attachments": True}).json()
    assert kinds(lan.get(f"/api/shared/{both['token']}").json()) == []
    assert lan.get(f"/api/shared/{token}").json()["messages"][1]["content"] == "It lasts two years [1]."
    assert local.get(url).json()["link"]["views"] == 4
    assert local.post(url, json={"expires_at": "2001-01-01T00:00:00+00:00"}).status_code == 400
    assert local.post(url, json={"expires_at": "not a date"}).status_code == 400
    assert local.post(url, json={"expires_at": future()}).json()["link"]["expires_at"]
    assert lan.get(f"/api/shared/{token}").status_code == 200
    with services.database.transaction() as conn:
        conn.execute("UPDATE shared_links SET expires_at = ?", ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),))
    assert lan.get(f"/api/shared/{token}").status_code == 410
    status = local.get(url).json()["link"]
    assert status["expired"] is True and status["views"] == 5                    # the expired opening is not counted
    renewed = local.post(url, json={}).json()["link"]                           # options reset: permanent again
    assert renewed["expires_at"] is None and lan.get(f"/api/shared/{token}").status_code == 200


def test_list_of_own_links_and_revoke(app):
    local, lan = TestClient(app, client=LOCAL), TestClient(app, client=LAN)
    _, owner = register(local, "owner")
    _, alice = register(lan, "alice")
    _, bob = register(lan, "bob")
    alice_chat = lan.post("/api/conversations", json={}, headers=alice).json()
    token = lan.post(f"/api/conversations/{alice_chat['id']}/share", json={"exclude_sources": True},
                     headers=alice).json()["token"]
    mine = lan.get("/api/share-links", headers=alice).json()["links"]
    assert [link["token"] for link in mine] == [token] and mine[0]["title"] and mine[0]["exclude_sources"]
    assert lan.get("/api/share-links", headers=bob).json()["links"] == []
    assert lan.get("/api/share-links").status_code == 401                       # not under the open /api/shared/
    assert lan.delete(f"/api/conversations/{alice_chat['id']}/share", headers=bob).status_code == 404
    assert lan.post(f"/api/conversations/{alice_chat['id']}/share", json={"expires_at": future()},
                    headers=bob).status_code == 404
    assert local.get("/api/share-links").json()["links"] == []                  # the guest's own list
    assert lan.delete(f"/api/conversations/{alice_chat['id']}/share", headers=alice).status_code == 200
    assert lan.get("/api/share-links", headers=alice).json()["links"] == []
    assert lan.get(f"/api/shared/{token}").status_code == 404


def test_public_view_defaults_are_unchanged():
    conversation = {"title": "T", "updated_at": "now"}
    messages = [{"id": "1", "role": "assistant", "content": "x", "attachments": [{"name": "a.png"},
                                                                                 {"kind": "sources", "name": "s"},
                                                                                 {"kind": "arena", "name": "a"}]}]
    view = public_view(conversation, messages, "")
    assert [a["name"] for a in view["messages"][0]["attachments"]] == ["a.png", "s"]
