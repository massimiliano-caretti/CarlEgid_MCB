"""
The chat's Desktop chip through the real engine (engine/api/routes/system/desktop_capture.py, DESK-02): off by default
(404 and no config flag, the session module never imported); on, the local owner turns a chat's chip on and off,
switching it off stops the chat's running session at once with its inputs released; an unknown chat answers 404 and a
connection from the network is never the owner of it. The mode picker next to the chip: the owner picks guide /
simulation / background / direct (direct only where it is offered: 409 with why otherwise), a running session of another
mode ends, the state says why Diretta is greyed out; a network connection never sets it. The state carries this
desktop's capability matrix (DESK-15) and In background / Diretta are refused (409) where it does not confirm them;
every test runs on a fake platform (tests/support/desktop_platform.py), never on this machine's desktop.
"""

from __future__ import annotations

import asyncio
import sys

import pytest
from fastapi.testclient import TestClient

from tests.support.desktop_platform import fake_platform
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

PATH = "/api/system/desktop-agent/chat"
X11_MATRIX = {"id": "linux-x11", "label": "Linux X11", "offered": ["guide", "simulation", "background", "direct"],
              "capabilities": [{"id": capability, "state": "absent" if capability == "overlay" else "simulated"}
                               for capability in ("capture.screen", "capture.window", "input.keyboard",
                                                  "input.pointer", "input.accessible", "a11y.tree", "windows.list",
                                                  "windows.focus", "overlay")]}


@pytest.fixture(autouse=True)
def _platform():
    with fake_platform("linux-x11"):
        yield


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
        assert _ok(owner.get(PATH, params={"conversation_id": chat})) == {
            "chat_id": chat, "on": False, "session": None, "mode": "guide", "direct": "off",
            "direct_why": "direct control is off (desktop_agent.direct_control): guide, simulation and background only",
            "background": "", "background_why": "", "platform": X11_MATRIX}
        assert _ok(owner.put(PATH, json={"conversation_id": chat, "on": True}))["on"] is True
        running = asyncio.run(desk.open_session(settings, desk.Requester(desk.LOCAL_OWNER, chat), desk.SessionScope(
            frozenset({"editor"}), frozenset({"click"}), 5), env={"DISPLAY": ":96"}))
        released = []
        running.release_hooks.append(lambda: released.append("inputs released"))
        state = _ok(owner.get(PATH, params={"conversation_id": chat}))
        assert state["on"] is True and state["session"]["id"] == running.id
        off = _ok(owner.put(PATH, json={"conversation_id": chat, "on": False}))
        assert {key: off[key] for key in ("chat_id", "on", "session", "mode")} == {
            "chat_id": chat, "on": False, "session": None, "mode": "guide"}
        assert running.state == desk.CANCELLED and released == ["inputs released"]
        assert owner.get(PATH, params={"conversation_id": "not-a-chat"}).status_code == 404
    desk.stop_all("test end")


def test_a_network_connection_never_controls_it(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.50", 50000)) as remote:
        remote.app.state.services.settings.desktop_agent.enabled = True
        assert remote.put(PATH, json={"conversation_id": "x", "on": True}).status_code in (401, 403)


def test_the_chat_stop_button_stops_the_desktop_first(isolated_settings):
    """DESK-03: the chat's Stop reaches its desktop session's priority stop (inputs released), never waiting for the
    model; the desktop stays stopped until the chip is switched on again."""
    from engine.tools.desktop import session as desk

    with _client() as owner:
        settings = owner.app.state.services.settings
        settings.desktop_agent.enabled = True
        settings.desktop_agent.watchdog_s = 0
        chat = _ok(owner.post("/api/conversations", json={}))["id"]
        _ok(owner.put(PATH, json={"conversation_id": chat, "on": True}))
        running = asyncio.run(desk.open_session(settings, desk.Requester(desk.LOCAL_OWNER, chat), desk.SessionScope(
            frozenset({"editor"}), frozenset({"click"}), 5), env={"DISPLAY": ":89"}))
        released = []
        running.release_hooks.append(lambda: released.append("inputs released"))
        assert owner.post(f"/api/chat/{chat}/stop").status_code == 200
        assert running.state == desk.CANCELLED and released == ["inputs released"]
        assert "stopped" in running.end_reason and running.switch.tripped.source == "button"
        _ok(owner.put(PATH, json={"conversation_id": chat, "on": True}))           # the owner's explicit resume
        assert running.switch.tripped is None
    desk.stop_all("test end")
    desk._LEASES.clear()


def test_a_desktop_card_is_approved_only_by_the_local_owner_never_by_a_script(isolated_settings):
    """DESK-CONFIRM: the chat's permission route refuses a script's or a network user's approval of a desktop card."""
    from engine.security.permissions.permission_manager import PendingRequest
    from engine.tools.desktop import confirm

    def pending(client, chat: str, request_id: str):
        loop = asyncio.new_event_loop()
        client.app.state.services.permissions._pending[request_id] = PendingRequest(
            request_id, chat, "mouse_click", loop.create_future())
        issued = confirm.BROKER.issue(desktop="x11:88", chat_id=chat, action="click", target="Send", effect="sends",
                                      risk="send", identity=confirm.Identity(window="Mail"), seconds=30)
        issued.request_id = request_id
        return issued

    with _client() as owner:
        chat = _ok(owner.post("/api/conversations", json={}))["id"]
        card = pending(owner, chat, "desk-req-1")
        answer = owner.post("/api/permissions/desk-req-1", json={"decision": "confirm_destructive", "by": "script"})
        assert answer.status_code == 403 and card.approver is None
        assert owner.post("/api/permissions/desk-req-1", json={"decision": "confirm_destructive"}).status_code == 200
        assert card.approver == confirm.Approver(confirm.LOCAL_OWNER, local=True, via="interface")
        refused = pending(owner, chat, "desk-req-2")
        assert owner.post("/api/permissions/desk-req-2", json={"decision": "deny", "by": "script"}).status_code == 200
        assert refused.approver is None
    confirm.BROKER.cards.clear()


MODE = "/api/system/desktop-agent/mode"


def test_the_owner_picks_the_mode_and_a_running_session_of_another_mode_ends(isolated_settings, monkeypatch):
    from engine.tools.desktop import chat_mode, modes
    from engine.tools.desktop import session as desk

    with _client() as owner:
        settings = owner.app.state.services.settings
        settings.desktop_agent.enabled = True
        settings.desktop_agent.watchdog_s = 0
        chat = _ok(owner.post("/api/conversations", json={}))["id"]
        _ok(owner.put(PATH, json={"conversation_id": chat, "on": True}))
        assert _ok(owner.put(MODE, json={"conversation_id": chat, "mode": "background"}))["mode"] == "background"
        running = asyncio.run(desk.open_session(settings, desk.Requester(desk.LOCAL_OWNER, chat), desk.SessionScope(
            frozenset({modes.ANY_APP}), frozenset({"click"}), 5, mode="background"), env={"DISPLAY": ":87"}))
        state = _ok(owner.put(MODE, json={"conversation_id": chat, "mode": "simulation"}))
        assert state["mode"] == "simulation" and state["session"] is None and running.state == desk.CANCELLED
        assert _ok(owner.get(PATH, params={"conversation_id": chat}))["mode"] == "simulation"
        refused = owner.put(MODE, json={"conversation_id": chat, "mode": "direct"})       # direct_control off
        assert refused.status_code == 409 and chat_mode.chat_mode(chat) == "simulation"
        assert owner.put(MODE, json={"conversation_id": chat, "mode": "turbo"}).status_code == 422
        settings.desktop_agent.direct_control = True
        monkeypatch.setattr(modes, "takeover_detectable", lambda env=None, xinput2=None: (False, "a Wayland desktop"))
        state = _ok(owner.get(PATH, params={"conversation_id": chat}))
        assert state["direct"] == "takeover" and "Wayland" in state["direct_why"]
        assert owner.put(MODE, json={"conversation_id": chat, "mode": "direct"}).status_code == 409
        monkeypatch.setattr(modes, "takeover_detectable", lambda env=None, xinput2=None: (True, ""))
        assert _ok(owner.put(MODE, json={"conversation_id": chat, "mode": "direct"}))["direct"] == ""
        assert owner.put(MODE, json={"conversation_id": "not-a-chat", "mode": "guide"}).status_code == 404
    desk.stop_all("test end")
    desk._LEASES.clear()
    chat_mode.forget_all()


def test_the_mode_is_off_with_the_agent_and_never_set_from_the_network(isolated_settings):
    from engine.main import create_app

    with _client() as owner:
        chat = _ok(owner.post("/api/conversations", json={}))["id"]
        assert owner.put(MODE, json={"conversation_id": chat, "mode": "guide"}).status_code == 404
    with TestClient(create_app(), client=("192.168.1.50", 50000)) as remote:
        remote.app.state.services.settings.desktop_agent.enabled = True
        assert remote.put(MODE, json={"conversation_id": "x", "mode": "direct"}).status_code in (401, 403)


def test_the_chip_and_the_mode_come_back_after_a_restart_and_no_session_runs(isolated_settings):
    """The chip and the mode are the owner's choices (data/desktop_chats.json): a restarted engine shows them again,
    with no desktop session running and nothing to resume."""
    from engine.tools.desktop import chat_mode
    from engine.tools.desktop import session as desk

    with _client() as owner:
        settings = owner.app.state.services.settings
        settings.desktop_agent.enabled = True
        chat = _ok(owner.post("/api/conversations", json={}))["id"]
        plain = _ok(owner.post("/api/conversations", json={}))["id"]
        _ok(owner.put(PATH, json={"conversation_id": chat, "on": True}))
        _ok(owner.put(MODE, json={"conversation_id": chat, "mode": "background"}))
        saved = settings.paths.data_dir / "desktop_chats.json"
        assert saved.is_file() and saved.stat().st_mode & 0o777 == 0o600
    desk.stop_all("the engine stops")                    # the process ends: the memory goes with it
    chat_mode.forget_all()
    with _client() as owner:
        owner.app.state.services.settings.desktop_agent.enabled = True
        state = _ok(owner.get(PATH, params={"conversation_id": chat}))
        assert {key: state[key] for key in ("on", "mode", "session")} == {"on": True, "mode": "background",
                                                                          "session": None}
        fresh = _ok(owner.get(PATH, params={"conversation_id": plain}))         # never touched: off, guide
        assert (fresh["on"], fresh["mode"]) == (False, "guide")
        assert not desk._SESSIONS
    desk.stop_all("test end")
    desk._LEASES.clear()
    chat_mode.forget_all()


def test_a_desktop_that_cannot_confirm_its_input_offers_guide_and_simulation_only(isolated_settings, monkeypatch):
    """Windows is built behind fakes and not verified (DESK-15): the state shows its matrix, In background and
    Diretta are greyed out with the platform as the reason, and picking them answers 409 (the mode is unchanged)."""
    from engine.tools.desktop import chat_mode, modes

    monkeypatch.setattr(modes, "takeover_detectable", lambda env=None, xinput2=None: (True, ""))
    with fake_platform("windows"), _client() as owner:
        settings = owner.app.state.services.settings
        settings.desktop_agent.enabled = True
        settings.desktop_agent.direct_control = True
        chat = _ok(owner.post("/api/conversations", json={}))["id"]
        state = _ok(owner.put(PATH, json={"conversation_id": chat, "on": True}))
        assert (state["background"], state["direct"]) == ("platform", "platform")
        assert "Windows has not confirmed" in state["background_why"] and "keyboard" in state["direct_why"]
        assert state["platform"]["id"] == "windows" and state["platform"]["offered"] == ["guide", "simulation"]
        assert {item["state"] for item in state["platform"]["capabilities"]} == {"not_verified", "absent"}
        for mode in ("background", "direct"):
            refused = owner.put(MODE, json={"conversation_id": chat, "mode": mode})
            assert refused.status_code == 409 and chat_mode.chat_mode(chat) == "guide"
        assert "In background" in refused.json()["detail"] or "Direct" in refused.json()["detail"]
        assert _ok(owner.put(MODE, json={"conversation_id": chat, "mode": "simulation"}))["mode"] == "simulation"
    chat_mode.forget_all()
