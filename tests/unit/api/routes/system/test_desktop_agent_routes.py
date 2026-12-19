"""
The chat's Desktop chip through the real engine (engine/api/routes/system/desktop_capture.py, DESK-02): off by default
(404 and no config flag, the session module never imported); on, the local owner turns a chat's chip on and off,
switching it off stops the chat's running session at once with its inputs released; an unknown chat answers 404 and a
connection from the network is never the owner of it.
"""

from __future__ import annotations

import asyncio
import sys

from fastapi.testclient import TestClient

from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

PATH = "/api/system/desktop-agent/chat"


def test_off_by_default_nothing_answers(isolated_settings):
    sys.modules.pop("engine.tools.desktop.session", None)
    with _client() as owner:
        chat = _ok(owner.post("/api/conversations", json={}))["id"]
        assert _ok(owner.get("/api/config"))["desktop_agent"] is False
        assert owner.get(PATH, params={"conversation_id": chat}).status_code == 404
        assert owner.put(PATH, json={"conversation_id": chat, "on": True}).status_code == 404
    assert "engine.tools.desktop.session" not in sys.modules


def test_the_owner_turns_the_chip_on_and_off_and_off_stops_the_session(isolated_settings):
    from engine.tools.desktop import session as desk

    with _client() as owner:
        settings = owner.app.state.services.settings
        settings.desktop_agent.enabled = True
        assert _ok(owner.get("/api/config"))["desktop_agent"] is True
        chat = _ok(owner.post("/api/conversations", json={}))["id"]
        assert _ok(owner.get(PATH, params={"conversation_id": chat})) == {"chat_id": chat, "on": False, "session": None}
        assert _ok(owner.put(PATH, json={"conversation_id": chat, "on": True}))["on"] is True
        running = asyncio.run(desk.open_session(settings, desk.Requester(desk.LOCAL_OWNER, chat), desk.SessionScope(
            frozenset({"editor"}), frozenset({"click"}), 5), env={"DISPLAY": ":96"}))
        released = []
        running.release_hooks.append(lambda: released.append("inputs released"))
        state = _ok(owner.get(PATH, params={"conversation_id": chat}))
        assert state["on"] is True and state["session"]["id"] == running.id
        off = _ok(owner.put(PATH, json={"conversation_id": chat, "on": False}))
        assert off == {"chat_id": chat, "on": False, "session": None}
        assert running.state == desk.CANCELLED and released == ["inputs released"]
        assert owner.get(PATH, params={"conversation_id": "not-a-chat"}).status_code == 404
    desk.stop_all("test end")


def test_a_network_connection_never_controls_it(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.50", 50000)) as remote:
        remote.app.state.services.settings.desktop_agent.enabled = True
        assert remote.put(PATH, json={"conversation_id": "x", "on": True}).status_code in (401, 403)
