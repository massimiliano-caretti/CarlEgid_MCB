"""
The chat spaces are gone (one chats' database): what older clients still send is accepted and ignored. The VS Code
extension names the "interlocutor" of a new chat and of a turn, a list may filter by it; a group chat's participants
are refused ([] accepted); no conversation carries "interlocutor", "user_label" or "participants" any more.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.unit.agents.runs.test_crash_resume import MODEL, offline


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


def test_an_interlocutor_is_accepted_and_ignored(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        assert client.get("/api/interlocutors").status_code == 404
        made = _ok(client.post("/api/conversations", json={"title": "code", "interlocutor": "carlegid"}))
        assert not {"interlocutor", "user_label", "participants"} & set(made)
        offline(services, [[{"message": {"content": "First answer."}, "done": True}],
                           [{"message": {"content": "Second answer."}, "done": True}]])
        for conversation_id in (made["id"], None):
            body = {"message": "hi", "model": MODEL, "interlocutor": "carlegid", "conversation_id": conversation_id}
            with client.stream("POST", "/api/chat", json=body) as answer:
                assert answer.status_code == 200
                text = "".join(answer.iter_text())
            assert "answer." in text and '"type": "error"' not in text
        listed = _ok(client.get("/api/conversations", params={"interlocutor": "person:someone"}))
        assert made["id"] in [chat["id"] for chat in listed]
        assert not any({"interlocutor", "user_label", "participants"} & set(chat) for chat in listed)
        assert not services.database.query("SELECT 1 FROM chat_spaces")
        assert not services.database.query("SELECT 1 FROM chat_sides")


def test_a_group_chat_is_refused_an_empty_list_is_ignored(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        chat = _ok(client.post("/api/conversations", json={}))
        assert client.patch(f"/api/conversations/{chat['id']}", json={"participants": ["someone"]}).status_code == 400
        updated = _ok(client.patch(f"/api/conversations/{chat['id']}", json={"participants": [], "title": "t"}))
        assert updated["title"] == "t" and "participants" not in updated
        row = client.app.state.services.database.query("SELECT participants FROM conversations WHERE id = ?",
                                                        (chat["id"],))
        assert row[0]["participants"] is None
