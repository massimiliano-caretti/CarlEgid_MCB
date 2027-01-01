"""
"Save a copy" (collab.ArtifactSettings.copy) is whole: the files of the asset store its version names come along under
the copy's own addresses, so deleting the original takes nothing from it; a file the version does not name (another
version's picture, a form's received upload) is not handed to who copies.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts.service import ArtifactService
from engine.assistant.artifacts.store import ArtifactNotFound, ArtifactStore
from engine.storage.database import Database

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


@pytest.fixture
def service(tmp_path):
    database = Database(tmp_path / "main.db")
    yield ArtifactService(ArtifactStore(database, tmp_path / "artifacts"))
    database.close()


def _shared(service, made: dict) -> dict:
    service.set_member(made["id"], "u1", "u2", "viewer")
    return service.copy(made["id"], "u2", "Mine")


@pytest.fixture(autouse=True)
def accounts(service):
    with service.store.database.transaction() as conn:
        for name in ("u1", "u2"):
            conn.execute("INSERT INTO users (id, username, display_name, password_hash, created_at) VALUES "
                         "(?, ?, ?, 'x', '')", (name, name, name))


def test_the_copy_has_its_own_pictures(service):
    made = service.create("u1", "Plan", [{"path": "board.json", "content": "{}"}], kind="whiteboard")
    shown = service.add_asset(made["id"], "u1", "a.png", PNG, "image/png")
    hidden = service.add_asset(made["id"], "u1", "private.png", PNG + b"1", "image/png")
    board = {"items": [{"id": "p1", "type": "image", "x": 0, "y": 0, "w": 9, "h": 9, "src": shown["url"]}]}
    service.publish(made["id"], "u1", [{"path": "board.json", "content": json.dumps(board)}])

    copy = _shared(service, made)
    assets = service.store.assets(copy["id"])
    assert [(asset["name"], asset["type"], asset["user_id"]) for asset in assets] == [("a.png", "image/png", "u2")]
    own = f"/a/{copy['id']}/_assets/{assets[0]['id']}"
    for path in ("board.json", "index.html"):
        text = service.store.read_file(copy["id"], 1, path)[0].decode("utf-8")
        assert own in text and made["id"] not in text and shown["id"] not in text and hidden["id"] not in text
    assert service.store.read_file(made["id"], 2, "board.json")[0].decode().count(shown["url"]) == 1     # untouched

    assert service.delete(made["id"], "u1")
    assert service.store.read_blob(copy["id"], assets[0]["sha256"], assets[0]["size"]) == PNG


def test_an_audio_named_by_its_id_comes_along(service):
    made = service.create("u1", "Voice", [{"path": "voice.json", "content": "{}"}], kind="voice")
    audio = service.add_asset(made["id"], "u1", "v.wav", b"RIFF0000WAVE", "audio/wav")
    script = {"text": "Hello", "history": [{"asset_id": audio["id"], "duration": 1.0, "text": "Hello"}]}
    service.publish(made["id"], "u1", [{"path": "voice.json", "content": json.dumps(script)}])
    copy = _shared(service, made)
    asset, = service.store.assets(copy["id"])
    kept = json.loads(service.store.read_file(copy["id"], 1, "voice.json")[0])
    assert kept["history"][0]["asset_id"] == asset["id"] != audio["id"]


def test_a_picture_that_is_gone_does_not_stop_the_copy(service):
    made = service.create("u1", "Page", [{"path": "index.html", "content": "<p>x</p>"}])
    lost = service.add_asset(made["id"], "u1", "a.png", PNG, "image/png")
    service.publish(made["id"], "u1", [{"path": "index.html", "content": f'<img src="{lost["url"]}">'}])
    (service.store._blob_folder(made["id"]) / lost["sha256"]).unlink()
    with pytest.raises(ArtifactNotFound):
        service.store.read_blob(made["id"], lost["sha256"], lost["size"])
    copy = _shared(service, made)
    assert service.store.assets(copy["id"]) == [] and copy["current_version"] == 1
