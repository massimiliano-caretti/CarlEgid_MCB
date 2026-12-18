"""
A forked chat copies its attachments (engine/storage/fork_files.py, POST /api/conversations/{id}/fork):

  - the fork's messages point at the fork's own copies (new ids, data/files/<fork>/), in the attachment dicts and in
    the "/api/files/<id>" links and paths written in the texts; deleting the source chat never breaks the fork;
  - only the files of the source chat that the copied messages reference are copied;
  - size-aware: a file over the upload limit is hard-linked (no extra space); copies that would take too much of the
    free disk space refuse the fork with nothing created;
  - atomic: a failure while writing the fork removes the fork's fresh folder and leaves no rows;
  - per user: a network user cannot fork another user's chat; safety.fork_copies_attachments off = as before.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from engine.storage.temporary_chat import chat_folder


@pytest.fixture()
def app_clients(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        registered = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()
        network = TestClient(app, client=("192.168.1.50", 50000))
        yield local, network, {"Authorization": f"Bearer {registered['token']}"}, app.state.services


def chat_with_attachments(services, user_id=None):
    """A chat whose first turn attaches a file and links a generated one; a later turn attaches a third."""
    store = services.conversations
    chat = store.create_conversation(user_id=user_id)
    upload = services.files.save_bytes(chat["id"], "notes.txt", b"my notes", origin="upload")
    image = services.files.save_bytes(chat["id"], "plot.png", b"\x89PNG fake", origin="generated")
    later = services.files.save_bytes(chat["id"], "later.txt", b"later", origin="upload")
    first = store.add_message(chat["id"], "user", "look at this", attachments=[upload])
    store.add_message(chat["id"], "assistant", f"Here: ![plot](/api/files/{image['id']}) saved in {image['path']}")
    store.add_message(chat["id"], "user", "and this", attachments=[later])
    store.add_message(chat["id"], "assistant", "ok")
    return chat, first, upload, image, later


def test_fork_survives_the_deletion_of_the_source(app_clients):
    local, _network, _mario, services = app_clients
    chat, first, upload, image, later = chat_with_attachments(services)
    response = local.post(f"/api/conversations/{chat['id']}/fork", json={"message_id": first["id"]})
    assert response.status_code == 200, response.text
    fork = response.json()
    assert "attachments_shared" not in fork
    messages = services.conversations.list_messages(fork["id"])
    attachment = messages[0]["attachments"][0]
    assert attachment["id"] != upload["id"] and attachment["conversation_id"] == fork["id"]
    assert attachment["url"] == f"/api/files/{attachment['id']}" and attachment["name"] == "notes.txt"
    copied_image = services.files.get(messages[1]["content"].split("/api/files/")[1].split(")")[0])
    assert copied_image["conversation_id"] == fork["id"] and copied_image["path"] in messages[1]["content"]
    assert image["path"] not in messages[1]["content"]
    fork_folder = chat_folder(services.settings.paths.files_dir, fork["id"], "files")
    assert sorted(p.name for p in fork_folder.iterdir()) == ["notes.txt", "plot.png"]       # not "later.txt"
    # The source chat is unchanged
    source_messages = services.conversations.list_messages(chat["id"])
    assert source_messages[0]["attachments"][0]["id"] == upload["id"]
    # Delete the source, then open the fork's attachments
    assert local.delete(f"/api/conversations/{chat['id']}").status_code == 200
    assert not Path(upload["path"]).exists()
    opened = local.get(attachment["url"])
    assert opened.status_code == 200 and opened.content == b"my notes"
    assert local.get(f"/api/files/{copied_image['id']}").content == b"\x89PNG fake"


def test_off_keeps_the_source_files(app_clients):
    local, _network, _mario, services = app_clients
    services.settings.safety.fork_copies_attachments = False
    chat, first, upload, _image, _later = chat_with_attachments(services)
    fork = local.post(f"/api/conversations/{chat['id']}/fork", json={"message_id": first["id"]}).json()
    messages = services.conversations.list_messages(fork["id"])
    source = services.conversations.list_messages(chat["id"])
    assert messages[0]["attachments"] == source[0]["attachments"]
    assert messages[1]["content"] == source[1]["content"]
    assert not (chat_folder(services.settings.paths.files_dir, fork["id"], "files")).exists()


def test_large_file_is_hard_linked(app_clients, monkeypatch):
    from engine.api.routes.files import files as routes_files

    local, _network, _mario, services = app_clients
    monkeypatch.setattr(routes_files, "MAX_UPLOAD_BYTES", 4)
    chat, first, upload, _image, _later = chat_with_attachments(services)
    fork = local.post(f"/api/conversations/{chat['id']}/fork", json={"message_id": first["id"]}).json()
    copy = services.conversations.list_messages(fork["id"])[0]["attachments"][0]
    assert Path(copy["path"]).stat().st_ino == Path(upload["path"]).stat().st_ino          # same data, no extra space
    local.delete(f"/api/conversations/{chat['id']}")
    assert local.get(copy["url"]).content == b"my notes"


def _chat_file_folders(services) -> set:
    """Every chat's files folder: at the place of before and in each home's media (media_home.py)."""
    from engine.storage import media_home

    paths = services.settings.paths
    bases = [paths.files_dir, *media_home.chat_bases(paths.data_dir, "files")]
    return {folder for base in bases if base.is_dir() for folder in base.iterdir()}


def test_not_enough_disk_space_creates_nothing(app_clients, monkeypatch):
    from engine.storage import fork_files

    local, _network, _mario, services = app_clients
    chat, first, _upload, _image, _later = chat_with_attachments(services)
    before = {c["id"] for c in services.conversations.list_conversations(user_id=None)}
    folders = _chat_file_folders(services)
    monkeypatch.setattr(fork_files, "_free_bytes", lambda folder: 10)
    response = local.post(f"/api/conversations/{chat['id']}/fork", json={"message_id": first["id"]})
    assert response.status_code == 507
    assert {c["id"] for c in services.conversations.list_conversations(user_id=None)} == before
    assert _chat_file_folders(services) == folders


def test_failure_while_writing_the_fork_leaves_nothing(app_clients, monkeypatch):
    local, _network, _mario, services = app_clients
    chat, first, _upload, _image, _later = chat_with_attachments(services)
    folders = _chat_file_folders(services)
    rows = len(services.database.query("SELECT id FROM files"))

    def broken(conn):
        raise RuntimeError("disk error")

    original = services.conversations.fork_conversation
    monkeypatch.setattr(services.conversations, "fork_conversation",
                        lambda *args, **kwargs: original(*args, **{**kwargs, "on_insert": broken}))
    with pytest.raises(RuntimeError):
        local.post(f"/api/conversations/{chat['id']}/fork", json={"message_id": first["id"]})
    assert _chat_file_folders(services) == folders
    assert len(services.database.query("SELECT id FROM files")) == rows
    assert len(services.conversations.list_conversations(user_id=None)) == 1


def test_network_user_forks_only_their_own_chats(app_clients):
    local, network, mario, services = app_clients
    mario_id = services.users.find_by_username("mario")["id"]
    other, other_first, *_ = chat_with_attachments(services)
    assert network.post(f"/api/conversations/{other['id']}/fork", json={"message_id": other_first["id"]},
                        headers=mario).status_code == 404
    own, first, upload, *_ = chat_with_attachments(services, user_id=mario_id)
    response = network.post(f"/api/conversations/{own['id']}/fork", json={"message_id": first["id"]}, headers=mario)
    assert response.status_code == 200, response.text
    fork = response.json()
    assert fork["user_id"] == mario_id
    copy = services.conversations.list_messages(fork["id"])[0]["attachments"][0]
    assert copy["id"] != upload["id"] and copy["conversation_id"] == fork["id"]
