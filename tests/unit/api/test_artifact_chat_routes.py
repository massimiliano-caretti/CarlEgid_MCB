"""
The chat inside an artifact through the real engine (engine/assistant/artifacts/chats.py, routes/files/artifact_chat.py):
GET answers no chat until POST makes it; POST again gives the same conversation (its history reopens with the artifact);
each artifact and each account has its own; an account it is shared with gets his own chat, another account a 404; the
artifact's chat stays out of the sidebar's list; deleting the artifact drops the link and the chat appears there again.
"""

from __future__ import annotations

from tests.unit.api.test_artifact_routes import _register
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

DOC = {"title": "Plan", "kind": "document", "files": [{"path": "index.md", "content": "# Plan\n\n## One\n\nText.\n"}]}


def _user_id(client, headers) -> str:
    return _ok(client.get("/api/auth/me", headers=headers))["user"]["id"]


def test_one_chat_per_artifact_and_account(isolated_settings):
    with _client() as client:
        ada, maxi, eve = _register(client, "ada"), _register(client, "maxi"), _register(client, "eve")
        made = _ok(client.post("/api/artifacts", json=DOC, headers=ada))
        other = _ok(client.post("/api/artifacts", json=DOC, headers=ada))
        aid = made["id"]
        assert _ok(client.get(f"/api/artifacts/{aid}/chat", headers=ada)) == {"artifact_id": aid, "chat_id": None,
                                                                             "created": False}
        first = _ok(client.post(f"/api/artifacts/{aid}/chat", json={}, headers=ada))
        assert first["created"] is True and first["chat_id"]
        again = _ok(client.post(f"/api/artifacts/{aid}/chat", json={}, headers=ada))
        assert again == {**first, "created": False}
        assert _ok(client.get(f"/api/artifacts/{aid}/chat", headers=ada))["chat_id"] == first["chat_id"]
        conversation = _ok(client.get(f"/api/conversations/{first['chat_id']}", headers=ada))
        assert conversation["title"] == "Plan" and conversation["messages"] == []
        assert _ok(client.post(f"/api/artifacts/{other['id']}/chat", json={}, headers=ada))["chat_id"] != first["chat_id"]

        # another account: 404; a member: his own chat
        assert client.get(f"/api/artifacts/{aid}/chat", headers=eve).status_code == 404
        assert client.post(f"/api/artifacts/{aid}/chat", json={}, headers=eve).status_code == 404
        _ok(client.put(f"/api/artifacts/{aid}/members/{_user_id(client, maxi)}", json={"role": "editor"}, headers=ada))
        his = _ok(client.post(f"/api/artifacts/{aid}/chat", json={}, headers=maxi))
        assert his["created"] is True and his["chat_id"] != first["chat_id"]
        assert client.get(f"/api/conversations/{first['chat_id']}", headers=maxi).status_code in (403, 404)


def test_the_artifact_chat_is_out_of_the_sidebar_until_the_artifact_goes(isolated_settings, tmp_path):
    from engine.storage.conversation_store.store import ConversationStore
    from engine.storage.database import Database
    from engine.assistant.artifacts.store import ArtifactStore, file_changes
    from engine.assistant.artifacts.chats import ArtifactChats
    from types import SimpleNamespace

    database = Database(tmp_path / "main.db")
    try:
        conversations = ConversationStore(database)
        services = SimpleNamespace(database=database, conversations=conversations,
                                   settings=SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path)),
                                   artifacts=ArtifactStore(database, tmp_path / "artifacts"))
        record = services.artifacts.create(None, "Deck", file_changes(DOC["files"]), "document")
        plain = conversations.create_conversation(title="Plain")
        chat = ArtifactChats(services).open(record["id"], None)
        for chat_id in (plain["id"], chat["chat_id"]):
            conversations.add_message(chat_id, "user", "hi")
        assert [c["id"] for c in conversations.list_conversations()] == [plain["id"]]
        services.artifacts.delete(record["id"])
        assert {c["id"] for c in conversations.list_conversations()} == {plain["id"], chat["chat_id"]}
    finally:
        database.close()
