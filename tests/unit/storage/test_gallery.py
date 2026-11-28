"""
The Gallery's aggregate (engine/storage/gallery.py, UNS-12) on the real stores: one newest-first page of the user's
chats, chat files, artifacts and indexed documents; another user's things, temporary chats and artifacts' own chats
never; the files of no chat for the owner only; keyset pages that never repeat or skip an item; filters by kind,
name and period; counts on the first page; nothing written; every chat space read (storage.chat_spaces).
"""

from __future__ import annotations

import pytest

from engine.storage import gallery, space_ids
from engine.storage.chat_spaces import chat_space
from tests.support.chat_spaces_fixture import spaced_services, spaced_settings  # noqa: F401


def _chat(services, user_id, title, *, temporary=False, at=None):
    chat = services.conversations.create_conversation(title=title, user_id=user_id, temporary=temporary)
    services.conversations.add_message(chat["id"], "user", "hello")
    if at:
        with services.database.transaction() as conn:
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (at, chat["id"]))
    return chat


def _file(services, chat_id, name, at, tmp_path):
    path = tmp_path / name
    path.write_bytes(b"x")
    info = services.files.register(chat_id, path, origin="upload")
    with services.database.transaction() as conn:
        conn.execute("UPDATE files SET created_at = ? WHERE id = ?", (at, info["id"]))
    return info


def _user(services, name):
    return services.users.register(name, "segreta123")["id"]


def _artifact(services, title):
    from engine.assistant.artifacts.service import artifact_service

    return artifact_service(services).create(None, title, None, kind="page")


def _ids(found):
    return [item["id"] for item in found["items"]]


def test_one_page_newest_first_of_every_kind(services, tmp_path):
    chat = _chat(services, None, "Trip notes", at="2026-11-20T10:00:00+00:00")
    photo = _file(services, chat["id"], "beach.png", "2026-11-21T09:00:00+00:00", tmp_path)
    clip = _file(services, chat["id"], "waves.mp4", "2026-11-19T09:00:00+00:00", tmp_path)
    song = _file(services, chat["id"], "tune.mid", "2026-11-18T09:00:00+00:00", tmp_path)
    sheet = _file(services, chat["id"], "budget.csv", "2026-11-17T09:00:00+00:00", tmp_path)
    found = gallery.page(services.database, None, owner=True)
    assert _ids(found) == [photo["id"], chat["id"], clip["id"], song["id"], sheet["id"]]
    assert [item["kind"] for item in found["items"]] == ["image", "chat", "video", "audio", "file"]
    image = found["items"][0]
    assert image["thumb"] == f"/api/files/{photo['id']}?preview=true" and image["url"] == f"/api/files/{photo['id']}"
    assert image["chat_id"] == chat["id"] and image["chat_title"] == "Trip notes"
    assert found["next"] is None
    assert found["counts"] == {"chat": 1, "image": 1, "video": 1, "audio": 1, "file": 1, "artifact": 0, "document": 0}


def test_other_users_temporary_and_artifact_chats_never_appear(services, tmp_path):
    other = _user(services, "someone")
    mine = _chat(services, None, "mine")
    theirs = _chat(services, other, "theirs")
    _file(services, theirs["id"], "their.png", "2026-11-21T09:00:00+00:00", tmp_path)
    temporary = _chat(services, None, "secret", temporary=True)
    _file(services, temporary["id"], "secret.png", "2026-11-21T09:00:00+00:00", tmp_path)
    inside = _chat(services, None, "inside an artifact")
    record = _artifact(services, "Board")
    with services.database.transaction() as conn:
        conn.execute("INSERT INTO artifact_chats (artifact_id, conversation_id, created_at) VALUES (?, ?, ?)",
                     (record["id"], inside["id"], "2026-11-21T09:00:00+00:00"))
    assert _ids(gallery.page(services.database, None, owner=True, kinds="chat,image")) == [mine["id"]]
    assert _ids(gallery.page(services.database, other)) == [theirs["id"], *_ids(
        gallery.page(services.database, other, kinds="image"))]


def test_files_of_no_chat_are_the_owners_only(services, tmp_path):
    path = tmp_path / "system.log"
    path.write_text("x")
    loose = services.files.register(None, path, origin="generated")
    assert _ids(gallery.page(services.database, None, owner=True)) == [loose["id"]]
    assert _ids(gallery.page(services.database, None, owner=False)) == []


def test_keyset_pages_never_repeat_or_skip(services, tmp_path):
    chat = _chat(services, None, "many", at="2026-11-01T00:00:00+00:00")
    same = "2026-11-10T00:00:00+00:00"                        # equal dates: the id decides, across pages
    made = [_file(services, chat["id"], f"p{n}.png", same if n % 3 else f"2026-11-{10 + n:02d}T00:00:00+00:00",
                  tmp_path)["id"] for n in range(13)]
    seen, cursor, pages = [], None, 0
    while True:
        found = gallery.page(services.database, None, kinds="image", cursor=cursor, limit=4)
        assert (found["counts"] is None) == (cursor is not None)
        seen += _ids(found)
        pages += 1
        cursor = found["next"]
        if cursor is None:
            break
    assert pages == 4 and sorted(seen) == sorted(made) and len(set(seen)) == len(made)


def test_filters_by_kind_name_and_period(services, tmp_path):
    chat = _chat(services, None, "Holiday plan", at="2026-10-05T12:00:00+00:00")
    old = _file(services, chat["id"], "holiday.jpg", "2026-10-01T00:00:00+00:00", tmp_path)
    new = _file(services, chat["id"], "receipt.pdf", "2026-11-01T00:00:00+00:00", tmp_path)
    assert _ids(gallery.page(services.database, None, kinds="file")) == [new["id"]]
    assert _ids(gallery.page(services.database, None, query="HOLIDAY")) == [chat["id"], old["id"]]
    assert _ids(gallery.page(services.database, None, query="100%")) == []         # "%" is a literal
    period = gallery.page(services.database, None, date_from="2026-10-02", date_to="2026-10-31T00:00:00Z")
    assert _ids(period) == [chat["id"]] and period["counts"]["chat"] == 1 and period["counts"]["image"] == 0
    with pytest.raises(gallery.GalleryError):
        gallery.page(services.database, None, kinds="secrets")
    with pytest.raises(gallery.GalleryError):
        gallery.page(services.database, None, cursor="nonsense")
    with pytest.raises(gallery.GalleryError):
        gallery.page(services.database, None, cursor="yesterday|abc")
    with pytest.raises(gallery.GalleryError):
        gallery.page(services.database, None, date_from="yesterday")


def test_artifacts_and_documents(services, tmp_path):
    record = _artifact(services, "Dashboard")
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "report.pdf").write_bytes(b"%PDF")
    with services.database.transaction() as conn:
        conn.execute("INSERT INTO knowledge_sources (id, user_id, path, status, created_at) VALUES "
                     "('s1', NULL, ?, 'ready', '2026-01-01T00:00:00+00:00')", (str(folder),))
        conn.execute("INSERT INTO knowledge_files (id, source_id, path, mtime, size, indexed_at) VALUES "
                     "('k1', 's1', ?, 1767225600, 4, '2026-01-01T00:00:00+00:00')", (str(folder / "report.pdf"),))
    found = gallery.page(services.database, None, kinds="artifact,document")
    assert [(item["kind"], item["name"]) for item in found["items"]] == [("artifact", "Dashboard"),
                                                                           ("document", "report.pdf")]
    assert found["items"][0]["id"] == record["id"] and found["items"][1]["at"] == "2026-01-01T00:00:00+00:00"
    assert _ids(gallery.page(services.database, None, query="docs", kinds="document")) == []   # the name, not the folder
    assert _ids(gallery.page(services.database, None, query="rep", kinds="document")) == ["k1"]


def test_nothing_is_written(services, tmp_path):
    chat = _chat(services, None, "read only")
    _file(services, chat["id"], "a.png", "2026-11-21T09:00:00+00:00", tmp_path)
    before = services.database.query("SELECT total_changes() AS n")[0]["n"]
    gallery.page(services.database, None, owner=True)
    assert services.database.query("SELECT total_changes() AS n")[0]["n"] == before


def test_every_chat_space_is_read(spaced_services, tmp_path):
    services = spaced_services
    plain = _chat(services, None, "with the person", at="2026-11-01T00:00:00+00:00")
    with chat_space(space_ids.system_space(None)):
        coding = _chat(services, None, "with CarlEgid", at="2026-11-02T00:00:00+00:00")
        shot = _file(services, coding["id"], "screen.png", "2026-11-03T00:00:00+00:00", tmp_path)
    assert _ids(gallery.page(services.database, None, owner=True)) == [shot["id"], coding["id"], plain["id"]]
