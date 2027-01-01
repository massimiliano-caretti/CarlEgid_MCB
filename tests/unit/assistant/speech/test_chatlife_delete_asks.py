"""
Deleting a chat that has an isolated worktree or recordings asks first (engine/api/chat_deletion.py,
DELETE /api/conversations/{id}?worktree=&recordings=):

  - a chat with neither is deleted exactly as before (same response);
  - with a worktree or recordings and no answer (an old client, the API without the new fields) the route refuses with
    409, reports what is attached and removes NOTHING;
  - worktree=merge writes the changes into the real folder (restore point) and the copy goes to the trash;
    worktree=discard moves the copy to the trash; worktree=keep leaves the copy and its branch alone;
  - recordings=delete deletes them with the chat, recordings=keep leaves them on disk;
  - a network user is asked about their own chat's recordings, never reaches another user's chat, and cannot have a
    worktree merged or discarded (folders of this computer are the owner's).
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout


def make_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "app.py").write_text("print('v1')\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "start")
    return repo


@pytest.fixture()
def app_clients(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        registered = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()
        network = TestClient(app, client=("192.168.1.50", 50000))
        yield local, network, {"Authorization": f"Bearer {registered['token']}"}, app.state.services


def add_recording(services, conversation_id, user_id=None, state="done"):
    from engine.assistant.speech.recording import FOLDER, RecordingStore

    store = RecordingStore(services.settings.paths.data_dir / FOLDER)
    recording = store.create(conversation_id, user_id, 30)
    store.chunk_path(recording, 0).write_bytes(b"audio")
    store.update(recording["id"], state=state)
    return store, store._folder(conversation_id, recording["id"])     # its chat's home (media_places.py)


def worktree_chat(services, tmp_path):
    from engine.coding.workspace import chat_worktree

    repo = make_repo(tmp_path)
    chat = services.conversations.create_conversation(user_id=None)
    services.conversations.update_conversation(chat["id"], code_folder=str(repo))
    worktree = asyncio.run(chat_worktree.start(services, services.conversations.get_conversation(chat["id"])))
    (worktree.path / "app.py").write_text("print('chat')\n")
    return chat, repo, worktree


def test_plain_chat_is_deleted_as_before(app_clients):
    local, _network, _mario, services = app_clients
    chat = services.conversations.create_conversation(user_id=None)
    assert local.get(f"/api/conversations/{chat['id']}/attached").json() == {"worktree": None, "recordings": []}
    response = local.delete(f"/api/conversations/{chat['id']}")
    assert response.status_code == 200 and response.json() == {"deleted": True}
    assert services.conversations.get_conversation(chat["id"]) is None


def test_recordings_without_an_answer_are_never_removed(app_clients):
    local, _network, _mario, services = app_clients
    chat = services.conversations.create_conversation(user_id=None)
    _store, folder = add_recording(services, chat["id"])
    refused = local.delete(f"/api/conversations/{chat['id']}")             # the API / an old client: no new fields
    assert refused.status_code == 409
    body = refused.json()
    assert body["missing"] == ["recordings"] and len(body["attached"]["recordings"]) == 1 and body["detail"]
    assert folder.is_dir() and services.conversations.get_conversation(chat["id"]) is not None
    assert local.delete(f"/api/conversations/{chat['id']}?recordings=maybe").status_code == 400
    assert folder.is_dir()
    # keep: the chat goes, the recording stays on disk
    kept = local.delete(f"/api/conversations/{chat['id']}?recordings=keep")
    assert kept.status_code == 200, kept.text
    assert kept.json()["recordings"]["choice"] == "keep" and folder.is_dir()
    assert services.conversations.get_conversation(chat["id"]) is None


def test_recordings_deleted_too_on_request(app_clients):
    local, _network, _mario, services = app_clients
    chat = services.conversations.create_conversation(user_id=None)
    _store, folder = add_recording(services, chat["id"])
    response = local.delete(f"/api/conversations/{chat['id']}?recordings=delete")
    assert response.status_code == 200, response.text
    assert not folder.exists() and not folder.parent.exists()


def test_recordings_being_written_up_are_not_deleted(app_clients):
    local, _network, _mario, services = app_clients
    chat = services.conversations.create_conversation(user_id=None)
    _store, folder = add_recording(services, chat["id"], state="notes")
    assert local.delete(f"/api/conversations/{chat['id']}?recordings=delete").status_code == 409
    assert folder.is_dir() and services.conversations.get_conversation(chat["id"]) is not None


def test_network_user_is_asked_about_their_own_recordings(app_clients):
    local, network, mario, services = app_clients
    mario_id = services.users.find_by_username("mario")["id"]
    chat = services.conversations.create_conversation(user_id=mario_id)
    _store, folder = add_recording(services, chat["id"], user_id=mario_id)
    other = services.conversations.create_conversation(user_id=None)
    _other_store, other_folder = add_recording(services, other["id"])
    # Another user's chat: not found, whatever the answer
    assert network.get(f"/api/conversations/{other['id']}/attached", headers=mario).status_code == 404
    assert network.delete(f"/api/conversations/{other['id']}?recordings=delete", headers=mario).status_code == 404
    assert other_folder.is_dir()
    assert network.get(f"/api/conversations/{chat['id']}/attached", headers=mario).json()["recordings"]
    assert network.delete(f"/api/conversations/{chat['id']}", headers=mario).status_code == 409
    assert folder.is_dir()
    assert network.delete(f"/api/conversations/{chat['id']}?recordings=delete", headers=mario).status_code == 200
    assert not folder.exists()


@needs_git
def test_worktree_needs_an_answer_and_keep_touches_nothing(app_clients, tmp_path):
    local, _network, _mario, services = app_clients
    chat, repo, worktree = worktree_chat(services, tmp_path)
    attached = local.get(f"/api/conversations/{chat['id']}/attached").json()
    assert attached["worktree"]["branch"] == worktree.branch and attached["worktree"]["change_count"] == 1
    refused = local.delete(f"/api/conversations/{chat['id']}")
    assert refused.status_code == 409 and refused.json()["missing"] == ["worktree"]
    assert worktree.path.is_dir() and services.conversations.get_conversation(chat["id"]) is not None
    kept = local.delete(f"/api/conversations/{chat['id']}?worktree=keep")
    assert kept.status_code == 200, kept.text
    assert kept.json()["worktree"]["choice"] == "keep"
    assert (worktree.path / "app.py").read_text() == "print('chat')\n"         # the copy is still there
    assert worktree.branch in git(repo, "branch", "--list")
    assert (repo / "app.py").read_text() == "print('v1')\n"


@needs_git
def test_worktree_merge_then_the_copy_goes_to_the_trash(app_clients, tmp_path):
    from engine.storage.trash import Trash

    local, _network, _mario, services = app_clients
    chat, repo, worktree = worktree_chat(services, tmp_path)
    response = local.delete(f"/api/conversations/{chat['id']}?worktree=merge")
    assert response.status_code == 200, response.text
    assert response.json()["worktree"]["written"] == ["app.py"]
    assert (repo / "app.py").read_text() == "print('chat')\n"
    assert not worktree.path.exists()
    assert Trash.for_services(services).list(chat["id"])                    # restorable


@needs_git
def test_worktree_discard_goes_to_the_trash_and_the_project_is_untouched(app_clients, tmp_path):
    from engine.storage.trash import Trash

    local, _network, _mario, services = app_clients
    chat, repo, worktree = worktree_chat(services, tmp_path)
    _store, folder = add_recording(services, chat["id"])
    both = local.delete(f"/api/conversations/{chat['id']}?worktree=discard")   # the recordings still need an answer
    assert both.status_code == 409 and both.json()["missing"] == ["recordings"]
    assert worktree.path.is_dir() and folder.is_dir()
    response = local.delete(f"/api/conversations/{chat['id']}?worktree=discard&recordings=keep")
    assert response.status_code == 200, response.text
    assert not worktree.path.exists() and (repo / "app.py").read_text() == "print('v1')\n"
    entries = Trash.for_services(services).list(chat["id"])
    assert entries and entries[0]["original"] == str(worktree.path)
    assert folder.is_dir()


@needs_git
def test_merge_conflict_deletes_nothing(app_clients, tmp_path):
    local, _network, _mario, services = app_clients
    chat, repo, worktree = worktree_chat(services, tmp_path)
    (repo / "app.py").write_text("print('mine')\n")                          # changed in the real folder meanwhile
    response = local.delete(f"/api/conversations/{chat['id']}?worktree=merge")
    assert response.status_code == 409
    assert (repo / "app.py").read_text() == "print('mine')\n" and worktree.path.is_dir()
    assert services.conversations.get_conversation(chat["id"]) is not None


@needs_git
def test_network_user_cannot_merge_or_discard_a_worktree(app_clients, tmp_path):
    from engine.coding.workspace import chat_worktree

    _local, network, mario, services = app_clients
    mario_id = services.users.find_by_username("mario")["id"]
    repo = make_repo(tmp_path)
    chat = services.conversations.create_conversation(user_id=mario_id)
    services.conversations.update_conversation(chat["id"], code_folder=str(repo))
    worktree = asyncio.run(chat_worktree.start(services, services.conversations.get_conversation(chat["id"])))
    for choice in ("merge", "discard"):
        assert network.delete(f"/api/conversations/{chat['id']}?worktree={choice}", headers=mario).status_code == 403
    assert worktree.path.is_dir() and services.conversations.get_conversation(chat["id"]) is not None
    assert network.delete(f"/api/conversations/{chat['id']}?worktree=keep", headers=mario).status_code == 200
    assert worktree.path.is_dir()


# --------------------------------------------------------------------------- #
# Web interface: the dialog asks for every attached part (delete_chat_dialog.js), driven in node
# --------------------------------------------------------------------------- #

DIALOG_SCRIPT = """
const layer = new FakeNode("div");
globalThis.document.getElementById = () => layer;
globalThis.document.addEventListener = () => {};
globalThis.document.removeEventListener = () => {};
FakeNode.prototype.querySelector = () => null;
FakeNode.prototype.focus = () => {};
FakeNode.prototype.remove = function () { if (this.parentNode) this.parentNode.removeChild(this); };
const { askDeletionChoices, answered, deletionQuery, keptNotes, partsToAsk } =
  await import("__JS__/components/delete_chat_dialog.js");
const results = {};
const attached = { worktree: { source: "/p", branch: "carlegid/chat-1", change_count: 1,
  changes: [{ path: "app.py", status: "modified" }] }, recordings: [{ id: "r1" }] };
results.parts = [partsToAsk(attached), partsToAsk({ worktree: null, recordings: [] }), partsToAsk(null)];
results.answered = [answered(attached, { worktree: "keep" }), answered(attached, { worktree: "keep", recordings: "keep" })];
results.query = [deletionQuery({ worktree: "merge", recordings: "delete" }), deletionQuery({})];
results.notes = keptNotes({ worktree: { choice: "keep", path: "/w" }, recordings: { choice: "keep", folder: "/r" } });
const pending = askDeletionChoices("Budget", attached);
const buttons = walk(layer).filter((n) => n.tagName === "button");
const confirm = buttons.find((b) => b.textContent === "Delete");
const radios = walk(layer).filter((n) => n.tagName === "input");
results.radios = radios.map((r) => r.value);
results.disabled = [confirm.disabled];
radios.find((r) => r.value === "discard").dispatchEvent({ type: "change" });
results.disabled.push(confirm.disabled);
radios.find((r) => r.attrs.name === "delete-recordings" && r.value === "keep").dispatchEvent({ type: "change" });
results.disabled.push(confirm.disabled);
confirm.click();
results.choices = await pending;
const cancelled = askDeletionChoices("Budget", attached);
walk(layer).filter((n) => n.tagName === "button").find((b) => b.textContent === "Cancel").click();
results.cancelled = await cancelled;
console.log(JSON.stringify(results));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_web_dialog_needs_an_answer_for_every_part():
    from tests.interface.test_slash_menu import FAKE_DOM, JS, run_node

    out = run_node(FAKE_DOM + DIALOG_SCRIPT)
    assert out["parts"] == [["worktree", "recordings"], [], []]
    assert out["answered"] == [False, True]
    assert out["query"] == ["?worktree=merge&recordings=delete", ""]
    assert out["notes"] == ["The worktree was kept: /w", "The recordings were kept: /r"]
    assert out["radios"] == ["merge", "discard", "keep", "delete", "keep"]
    assert out["disabled"] == [True, True, False]                  # nothing preselected: Delete waits for both answers
    assert out["choices"] == {"worktree": "discard", "recordings": "keep"}
    assert out["cancelled"] is None
    sidebar = (JS / "components" / "sidebar.js").read_text(encoding="utf-8")
    assert "chatAttachments(conversation.id)" in sidebar and "askDeletionChoices(" in sidebar
