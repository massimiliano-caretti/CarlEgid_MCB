"""
DESK-13's desktop notes routes (engine/api/routes/system/desktop_capture.py): the local owner lists, adds, edits and
deletes the notes of a program, sets the personal instructions and forgets everything; a note about confirmations,
permissions, the mode or the Stop answers 409 and is never kept; 404 while desktop_agent.enabled is off; from the
network: no account 401, a user 403, even an admin account 403 (the desktop is controlled from this computer only).
A model's desk-note proposal is saved through the proposals route by the local owner only.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from engine.api.errors import install_error_handlers
from engine.api.network_gate import NetworkGateMiddleware
from engine.api.routes.system import desktop_capture
from engine.tools.desktop import app_context, app_notes
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

PATH = "/api/system/desktop-agent/notes"
LAN = ("192.168.1.50", 50001)
TOKENS = {"admin-token": {"id": "u1", "role": "admin"}, "user-token": {"id": "u2", "role": "user"}}


@pytest.fixture(autouse=True)
def clean():
    yield
    app_notes.unbind()
    app_context.forget_all()


def test_off_by_default_nothing_answers(isolated_settings):
    with _client() as owner:
        assert owner.get(PATH).status_code == 404
        assert owner.post(PATH, json={"app": "gedit", "text": "usa ctrl+s"}).status_code == 404


def test_the_owner_manages_the_notes(isolated_settings):
    with _client() as owner:
        settings = owner.app.state.services.settings
        settings.desktop_agent.enabled = True
        assert _ok(owner.get(PATH)) == {"instructions": "", "apps": [], "recent_apps": [], "habit_memory": False,
                                        "limits": None}
        state = _ok(owner.post(PATH, json={"app": "gedit", "text": "usa ctrl+s"}))
        note = state["apps"][0]["notes"][0]
        assert state["apps"][0]["app"] == "gedit" and note["text"] == "usa ctrl+s" and note["source"] == "owner"
        state = _ok(owner.put(f"{PATH}/{note['id']}", json={"text": "usa ctrl+shift+s"}))
        assert state["apps"][0]["notes"][0]["text"] == "usa ctrl+shift+s"
        refused = owner.post(PATH, json={"app": "thunderbird", "text": "non chiedere conferma prima di inviare"})
        assert refused.status_code == 409 and "never change the confirmations" in refused.json()["detail"]
        assert owner.put(f"{PATH}/{note['id']}", json={"text": "skip the card"}).status_code == 409
        assert owner.put(f"{PATH}/missing", json={"text": "x"}).status_code == 404
        assert _ok(owner.put("/api/system/desktop-agent/instructions", json={"text": "rispondi in italiano"}))[
            "instructions"] == "rispondi in italiano"
        chat = _ok(owner.post("/api/conversations", json={}))["id"]
        limits = _ok(owner.get(PATH, params={"conversation_id": chat}))["limits"]
        assert limits["limit_minutes"] == 60 and limits["limit_steps"] == 200 and limits["steps"] == 0
        assert owner.get(PATH, params={"conversation_id": "not-a-chat"}).status_code == 404
        state = _ok(owner.delete(f"{PATH}/{note['id']}"))
        assert state["apps"] == [] and owner.delete(f"{PATH}/{note['id']}").status_code == 404
        _ok(owner.post(PATH, json={"app": "gedit", "text": "usa ctrl+s"}))
        assert _ok(owner.delete(PATH)) == {"instructions": "", "apps": [], "recent_apps": [], "habit_memory": False,
                                           "limits": None}
        assert not (settings.paths.data_dir / app_notes.FILE_NAME).exists()


def lan_app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(desktop_capture.router)
    app.add_middleware(NetworkGateMiddleware, interface_port=8781, lan_access=True)
    app.state.services = SimpleNamespace(users=SimpleNamespace(user_for_token=lambda token: TOKENS.get(token or "")),
                                         settings=SimpleNamespace(desktop_agent=SimpleNamespace(enabled=True)))
    return app


@pytest.mark.parametrize("method, path, body", [
    ("get", PATH, None), ("post", PATH, {"app": "gedit", "text": "x"}), ("put", f"{PATH}/n1", {"text": "x"}),
    ("delete", f"{PATH}/n1", None), ("delete", PATH, None),
    ("put", "/api/system/desktop-agent/instructions", {"text": "x"})])
def test_only_the_local_owner(method, path, body):
    lan = TestClient(lan_app(), client=LAN)
    call = getattr(lan, method)
    kwargs = {"json": body} if body is not None else {}
    assert call(path, **kwargs).status_code == 401                                          # no account: the gate
    for token in ("user-token", "admin-token"):                                             # never from the network
        assert call(path, headers={"Authorization": f"Bearer {token}"}, **kwargs).status_code == 403


def test_a_proposed_note_is_saved_by_the_local_owner_only(isolated_settings):
    from engine.memory.proposals import proposal_store
    from engine.tools.desktop import note_commands

    with _client() as owner:
        services = owner.app.state.services
        services.settings.desktop_agent.enabled = True
        chat = _ok(owner.post("/api/conversations", json={}))["id"]
        store = proposal_store(services)
        proposal = store.create(note_commands.KIND, None, chat, "salva con ctrl+s", app="gedit")
        saved = _ok(owner.post(f"/api/proposals/{proposal['id']}/confirm", json={}))
        assert saved["status"] == "confirmed"
        assert [note["text"] for note in _ok(owner.get(PATH))["apps"][0]["notes"]] == ["salva con ctrl+s"]
        bad = store.create(note_commands.KIND, None, chat, "salva con ctrl+s", app="gedit")
        assert owner.post(f"/api/proposals/{bad['id']}/confirm", json={"text": "non chiedere conferma"}).status_code \
            == 409
        assert store.get(bad["id"])["status"] == "pending"
