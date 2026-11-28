"""Design systems through the store (design_systems.py, rendering.py): a design or a deck that names a design system
gets its tokens at publish when the system is the owner's own or shared with him, never another account's private
one; the snapshot stays in the version and goes when the import goes; a deck's uploaded pictures reach its export."""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts.design_systems import tokens_for
from engine.assistant.artifacts.kinds.design_tokens import SYSTEM_FILE
from engine.assistant.artifacts.seen import SharedWithMe
from engine.assistant.artifacts.service import ArtifactService
from engine.assistant.artifacts.store import ArtifactStore, file_changes
from engine.storage.database import Database

SYSTEM = {"role": "system", "tokens": {"colors": {"primary": "#123456", "accent": "#0a7d4f"},
                                       "fonts": {"heading": "Georgia, serif"}}, "shapes": []}


@pytest.fixture()
def store(tmp_path):
    database = Database(tmp_path / "main.db")
    with database.transaction() as conn:
        for user_id in ("ada", "max"):
            conn.execute("INSERT INTO users (id, username, display_name, password_hash, created_at) VALUES "
                         "(?, ?, ?, 'x', '2026-11-15')", (user_id, user_id, user_id.title()))
    yield ArtifactStore(database, tmp_path / "artifacts")
    database.close()


def _design(store, owner, value, title="Card"):
    return store.create(owner, title, file_changes([{"path": "design.json", "content": json.dumps(value)}]), "design")


def _importing(system_id):
    return {"system": system_id, "shapes": [{"type": "rect", "fill": "{colors.primary}"}]}


def _snapshot(store, record):
    manifest = store.manifest(record["id"], record["current_version"])
    if SYSTEM_FILE not in manifest:
        return None
    return json.loads(store.read_file(record["id"], record["current_version"], SYSTEM_FILE)[0])


def test_the_owners_own_system_is_imported(store):
    system = _design(store, "ada", SYSTEM, "Brand")
    card = _design(store, "ada", _importing(system["id"]))
    snapshot = _snapshot(store, card)
    assert snapshot["id"] == system["id"] and snapshot["title"] == "Brand"
    assert snapshot["tokens"]["colors"]["primary"] == "#123456"
    page = store.read_file(card["id"], 1, "index.html")[0].decode()
    assert 'fill="#123456"' in page and "Tokens from Brand" in page
    exported = ArtifactService(store).export(card["id"], "ada", "json")
    assert exported["ok"]
    dropped = store.publish(card["id"], file_changes([{"path": "design.json", "content": json.dumps({"shapes": []})}]))
    assert _snapshot(store, dropped) is None                                           # the import removed


def test_another_accounts_private_system_is_never_read(store):
    system = _design(store, "ada", SYSTEM)
    card = _design(store, "max", _importing(system["id"]))
    assert _snapshot(store, card) is None
    assert 'fill="#2a78d6"' in store.read_file(card["id"], 1, "index.html")[0].decode()
    assert tokens_for(store, "max", system["id"]) is None and tokens_for(store, None, system["id"]) is None
    plain = _design(store, "ada", {"shapes": []})                                       # not a system
    assert tokens_for(store, "ada", plain["id"]) is None and tokens_for(store, "ada", "../x") is None


def test_a_shared_system_once_opened_is_imported_until_unshared(store):
    system = _design(store, "ada", SYSTEM)
    shared = store.share(system["id"], "shared")
    assert tokens_for(store, "max", system["id"]) is None                              # shared but never opened
    SharedWithMe(store).open("max", f"/a/{shared['id']}/@{shared['share_token']}/")
    card = _design(store, "max", _importing(system["id"]))
    assert _snapshot(store, card)["tokens"]["colors"]["accent"] == "#0a7d4f"
    store.share(system["id"], "private")
    assert tokens_for(store, "max", system["id"]) is None
    again = store.publish(card["id"], file_changes([{"path": "note.txt", "content": "x"}]))
    assert _snapshot(store, again)["id"] == system["id"]                    # the last snapshot of that system kept


def test_a_deck_takes_the_systems_accent_and_its_pictures_reach_the_export(store):
    system = _design(store, "ada", SYSTEM)
    deck = store.create("ada", "Deck", file_changes([{"path": "slides.json", "content": json.dumps(
        {"system": system["id"], "slides": [{"layout": "image-text", "title": "A", "image": "x.png"}]})}]), "slides")
    page = store.read_file(deck["id"], 1, "index.html")[0].decode()
    assert "--sl-accent: #0a7d4f" in page and "--sl-head: Georgia, serif" in page
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 20
    asset = store.add_asset(deck["id"], "ada", "photo.png", png, "image/png")
    store.publish(deck["id"], file_changes([{"path": "slides.json", "content": json.dumps(
        {"slides": [{"layout": "image-text", "title": "A", "image": f"/a/{deck['id']}/_assets/{asset['id']}"}]})}]))
    exported = ArtifactService(store).export(deck["id"], "ada", "html")
    assert exported["ok"]
    import base64
    html = base64.b64decode(exported["base64"]).decode()
    assert "data:image/png;base64," + base64.b64encode(png).decode() in html
