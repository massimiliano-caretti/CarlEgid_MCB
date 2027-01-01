"""
GRK-20, "Make a copy" of a chat received by link (POST /api/share-links/{token}/copy): the reader's OWN chat with what
the link shows (questions and answers; no reasoning, no tool output, no file; the source list only when the link shows
it), none of the source's folder, project or modes; the shared chat unchanged; a revoked or expired link copies nothing.
"""

from __future__ import annotations

from tests.unit.security.auth.test_multiuser import LAN, LOCAL, app, client_from, register  # noqa: F401 (fixture)


def _shared_chat(app, local, owner, **options):
    chat = local.post("/api/conversations", json={}, headers=owner).json()
    store = app.state.services.conversations
    store.add_message(chat["id"], "user", "Capitale d'Italia?", attachments=[{"kind": "image", "file_id": "f1",
                                                                              "name": "map.png"}])
    store.add_message(chat["id"], "assistant", "Roma.", thinking="secret reasoning",
                      attachments=[{"kind": "sources", "items": [{"title": "Atlas"}]}])
    store.add_message(chat["id"], "tool", "internal output", tool_call_id="x", tool_name="web_search")
    token = local.post(f"/api/conversations/{chat['id']}/share", json=options, headers=owner).json()["token"]
    return chat, token


def test_a_reader_copies_what_the_link_shows_into_a_chat_of_their_own(app):
    local, lan = client_from(app, LOCAL), client_from(app, LAN)
    _, owner = register(local, "autrice")
    reader_user, reader = register(lan, "lettore")
    chat, token = _shared_chat(app, local, owner)

    copied = lan.post(f"/api/share-links/{token}/copy", headers=reader)
    assert copied.status_code == 200, copied.text
    body = copied.json()
    assert body["copied"] == 2 and body["files_left"] == 1 and body["id"] != chat["id"]
    assert body["title"].endswith("(copy)")
    store = app.state.services.conversations
    mine = store.get_conversation(body["id"])
    assert mine["user_id"] == reader_user["id"] and not mine.get("project_id") and not mine.get("code_folder")
    messages = store.list_messages(body["id"])
    assert [(m["role"], m["content"]) for m in messages] == [("user", "Capitale d'Italia?"), ("assistant", "Roma.")]
    assert not messages[0].get("attachments") and not messages[1].get("thinking")
    assert [a["kind"] for a in messages[1]["attachments"]] == ["sources"]
    assert lan.get(f"/api/conversations/{body['id']}", headers=reader).status_code == 200          # the reader's own
    assert len(store.list_messages(chat["id"])) == 3                                              # source unchanged


def test_the_links_exclusions_hold_and_a_revoked_link_copies_nothing(app):
    local, lan = client_from(app, LOCAL), client_from(app, LAN)
    _, owner = register(local, "autrice")
    _, reader = register(lan, "lettore")
    chat, token = _shared_chat(app, local, owner, exclude_sources=True)
    body = lan.post(f"/api/share-links/{token}/copy", headers=reader).json()
    messages = app.state.services.conversations.list_messages(body["id"])
    assert all(not m.get("attachments") for m in messages)

    assert lan.post(f"/api/share-links/{token}/copy").status_code == 401                         # not signed in
    local.delete(f"/api/conversations/{chat['id']}/share", headers=owner)
    assert lan.post(f"/api/share-links/{token}/copy", headers=reader).status_code == 404
    assert lan.post("/api/share-links/not-a-real-token-123456/copy", headers=reader).status_code == 404
