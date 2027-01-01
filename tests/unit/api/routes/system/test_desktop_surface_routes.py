"""
DESK-14 through the real engine (engine/api/routes/system/desktop_capture.py, engine/tools/desktop/surface.py,
surface_clients.py): the owner's `carlegid desktop` route and the optional interface for EXTERNAL desktop clients.

Blocking acceptance:
  - a client without the act scope calling act is refused (403), and nothing reaches the desktop
  - any client calling approve, or resume on an owner's pause, is refused (403): the pause holds
  - a token of no client, a malformed one or none: 401; another client's token acts only as that client (its chat,
    its scopes), never as the first one
  - a peer that is not the loopback (the network, a request a proxy forwarded): 403
  - engine/integrations/mcp_server.py NEVER_EXPOSED is unchanged
  - with desktop_agent.client_interface (or enabled) off every new route answers 404 and nothing of the desktop agent
    is imported
"""

from __future__ import annotations

import sys

import pytest
from fastapi.testclient import TestClient

from tests.unit.api.test_web_contracts_owner_devices import _client, _ok
from tests.unit.tools.desktop.test_desktop_surface import fixture_desktop  # noqa: F401  (the fixture app)

COMMAND, CLIENTS = "/api/system/desktop-agent/command", "/api/system/desktop-agent/clients"
CLIENT_COMMAND, CAPABILITIES = "/api/desktop-clients/command", "/api/desktop-clients/capabilities"
DESKTOP_MODULES = ("engine.tools.desktop.session", "engine.tools.desktop.surface", "engine.tools.desktop.surface_clients")


def _switches(owner, clients: bool = True):
    settings = owner.app.state.services.settings
    settings.desktop_agent.enabled = True
    settings.desktop_agent.client_interface = clients
    settings.desktop_agent.watchdog_s = 0
    settings.desktop_agent.double_escape = False
    return settings


def _bearer(token: str | None) -> dict:
    return {"Authorization": f"Bearer {token}"} if token else {}


def _cleanup():
    from engine.tools.desktop import chat_mode, confirm, surface
    from engine.tools.desktop import session as desk
    from engine.tools.desktop import stop as desktop_stop

    desk.stop_all("test end")
    desk._LEASES.clear()
    chat_mode.forget_all()
    surface.forget()
    desktop_stop.rearm_all()
    confirm.BROKER.cards.clear()


@pytest.fixture
def owner(isolated_settings, fixture_desktop):  # noqa: F811
    with _client() as client:
        client.fixture = fixture_desktop
        _switches(client)
        yield client
    _cleanup()


def _start(owner, mode: str = "background") -> str:
    chat = _ok(owner.post("/api/conversations", json={}))["id"]
    started = _ok(owner.post(COMMAND, json={"command": "start", "conversation_id": chat, "arguments": {"mode": mode}}))
    assert started["on"] is True and started["mode"] == mode
    return chat


def _new_client(owner, chat: str, scopes=None, name: str = "editor") -> str:
    body = {"name": name, "conversation_id": chat, **({"scopes": scopes} if scopes is not None else {})}
    created = _ok(owner.post(CLIENTS, json=body))
    assert created["token"].startswith("cdc_") and created["client"]["chat_id"] == chat
    return created["token"]


# --------------------------------------------------------------------------- #
# Off: 404, nothing imported
# --------------------------------------------------------------------------- #

def test_off_every_new_route_answers_404_and_nothing_is_imported(isolated_settings, monkeypatch):
    for name in DESKTOP_MODULES:      # put back at the end: a module imported earlier (surface_steps) keeps its classes
        monkeypatch.delitem(sys.modules, name, raising=False)
    with _client() as owner:
        chat = _ok(owner.post("/api/conversations", json={}))["id"]
        assert _ok(owner.get("/api/config"))["desktop_clients"] is False
        assert owner.post(COMMAND, json={"command": "status", "conversation_id": chat}).status_code == 404
        assert owner.post(COMMAND, json={"command": "doctor"}).status_code == 404
        assert owner.get(CLIENTS).status_code == 404
        assert owner.post(CLIENTS, json={"name": "x", "conversation_id": chat}).status_code == 404
        assert owner.post(CLIENT_COMMAND, json={"command": "status"}, headers=_bearer("cdc_x")).status_code == 404
        assert owner.get(CAPABILITIES, headers=_bearer("cdc_x")).status_code == 404
        owner.app.state.services.settings.desktop_agent.enabled = True          # the agent on, clients still off
        assert owner.get(CLIENTS).status_code == 404
        assert owner.post(CLIENT_COMMAND, json={"command": "status"}, headers=_bearer("cdc_x")).status_code == 404
        assert _ok(owner.get("/api/config"))["desktop_clients"] is False
    assert not [name for name in DESKTOP_MODULES if name in sys.modules]


def test_never_exposed_of_the_mcp_server_is_unchanged():
    from engine.integrations import mcp_server

    assert mcp_server.NEVER_EXPOSED == frozenset({
        "code_mode", "run_helper", "find_tools", "ask_user", "load_instructions", "explore", "delegate_task",
        "delegate_parallel", "update_todos", "update_working_memory", "start_debugging", "recall_context", "remember",
        "forget", "team_task", "arena", "try_candidates", "run_skill", "think", "show_to_user", "show_data",
        "speak_replies", "wait_for"})
    assert not {name for name in mcp_server.DEFAULT_TOOLS if name.startswith(("desktop_", "mouse_", "keyboard_"))}


# --------------------------------------------------------------------------- #
# The owner's route (`carlegid desktop ...`)
# --------------------------------------------------------------------------- #

def test_the_owner_runs_the_commands_on_the_chat_session(owner):
    chat = _start(owner, "background")
    found = _ok(owner.post(COMMAND, json={"command": "locate", "conversation_id": chat,
                                          "arguments": {"label": "Search"}}))
    assert found["status"] == "found" and found["target"]["name"] == "Search"
    typed = _ok(owner.post(COMMAND, json={"command": "act", "conversation_id": chat,
                                          "arguments": {"action": "click", "label": "Search"}}))
    assert typed["status"] in ("done", "needs_confirmation", "not_in_mode")
    send = _ok(owner.post(COMMAND, json={"command": "act", "conversation_id": chat,
                                         "arguments": {"action": "click", "label": "Send"}}))
    assert send["status"] == "needs_confirmation" and send["sent"] is False and "CarlEgid window" in send["message"]
    assert owner.fixture.app.sent == 0
    assert _ok(owner.post(COMMAND, json={"command": "doctor"}))["status"] == "ok"
    assert owner.post(COMMAND, json={"command": "status", "conversation_id": "not-a-chat"}).status_code == 404
    assert owner.post(COMMAND, json={"command": "teleport", "conversation_id": chat}).status_code == 422


def test_a_program_the_engine_started_never_resumes_starts_or_acts(owner, monkeypatch):
    from engine.api.routes.system import desktop_capture

    chat = _start(owner)
    monkeypatch.setattr(desktop_capture, "_from_engine_child", lambda _request: True)
    for command in ("start", "resume", "act", "annotate"):
        refused = owner.post(COMMAND, json={"command": command, "conversation_id": chat,
                                            "arguments": {"action": "key", "keys": "ctrl+s", "label": "Send"}})
        assert refused.status_code == 403, command
    assert _ok(owner.post(COMMAND, json={"command": "pause", "conversation_id": chat}))["paused"]   # a stop: always
    assert _ok(owner.post(COMMAND, json={"command": "status", "conversation_id": chat}))["paused"]


def test_a_network_peer_is_never_the_owner_of_these_routes(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.50", 50000)) as remote:
        _switches(remote)
        assert remote.post(COMMAND, json={"command": "resume", "conversation_id": "x"}).status_code in (401, 403)
        assert remote.get(CLIENTS).status_code in (401, 403)


# --------------------------------------------------------------------------- #
# External clients: the blocking acceptance
# --------------------------------------------------------------------------- #

def test_a_client_without_the_act_scope_is_refused_and_nothing_is_sent(owner):
    _switches(owner)
    chat = _start(owner, "background")
    token = _new_client(owner, chat)                                    # default scopes: observe, status
    capabilities = _ok(owner.get(CAPABILITIES, headers=_bearer(token)))
    assert capabilities["scopes"] == ["observe", "status"] and "act" not in capabilities["commands"]
    assert {"pause", "stop"} <= set(capabilities["commands"]) and "resume" in capabilities["never"]
    refused = owner.post(CLIENT_COMMAND, json={"command": "act", "arguments": {"action": "click", "label": "Search"}},
                         headers=_bearer(token))
    assert refused.status_code == 403 and "act scope" in refused.json()["detail"]
    assert owner.post(CLIENT_COMMAND, json={"command": "annotate", "arguments": {"label": "Send"}},
                      headers=_bearer(token)).status_code == 403
    assert owner.fixture.app.inputs == 0 and owner.fixture.counter.calls == []
    seen = _ok(owner.post(CLIENT_COMMAND, json={"command": "observe"}, headers=_bearer(token)))
    assert seen["untrusted"] is True and {"Search", "Send"} <= {element["name"] for element in seen["elements"]}
    assert _ok(owner.post(CLIENT_COMMAND, json={"command": "status"}, headers=_bearer(token)))["mode"] == "background"


def test_no_client_approves_resumes_turns_on_or_picks_the_mode(owner):
    _switches(owner)
    chat = _start(owner, "background")
    every = ["observe", "status", "locate", "verify", "history", "annotate", "act"]
    token = _new_client(owner, chat, every, "all-scopes")
    _ok(owner.post(COMMAND, json={"command": "pause", "conversation_id": chat}))          # the OWNER's pause
    for command in ("approve", "resume", "confirm", "mode", "scopes", "grant"):
        refused = owner.post(CLIENT_COMMAND, json={"command": command, "arguments": {}}, headers=_bearer(token))
        assert refused.status_code == 403, command
    assert owner.post(CLIENT_COMMAND, json={"command": "start", "arguments": {"mode": "direct"}},
                      headers=_bearer(token)).status_code == 403
    assert owner.post(CLIENT_COMMAND, json={"command": "start"}, headers=_bearer(token)).status_code == 403  # paused
    state = _ok(owner.post(COMMAND, json={"command": "status", "conversation_id": chat}))
    assert state["paused"]["kind"] == "owner" and state["mode"] == "background"
    act = owner.post(CLIENT_COMMAND, json={"command": "act", "arguments": {"action": "click", "label": "Search"}},
                     headers=_bearer(token))
    assert act.status_code == 409 and "stopped" in act.json()["detail"]                   # the pause holds
    assert owner.fixture.app.inputs == 0
    _ok(owner.post(COMMAND, json={"command": "resume", "conversation_id": chat}))         # the owner resumes
    assert _ok(owner.post(COMMAND, json={"command": "status", "conversation_id": chat}))["paused"] is None
    _ok(owner.post(CLIENT_COMMAND, json={"command": "stop"}, headers=_bearer(token)))      # a stop: always allowed
    assert _ok(owner.post(COMMAND, json={"command": "status", "conversation_id": chat}))["on"] is False
    assert owner.post(CLIENT_COMMAND, json={"command": "start"}, headers=_bearer(token)).status_code == 403  # chip off
    assert owner.fixture.app.inputs == 0


def test_a_clients_pause_is_resumed_only_by_the_owner(owner):
    _switches(owner)
    chat = _start(owner)
    token = _new_client(owner, chat, ["status", "act"])
    paused = _ok(owner.post(CLIENT_COMMAND, json={"command": "pause"}, headers=_bearer(token)))
    assert paused["paused"]["by"] == "client editor"
    assert owner.post(CLIENT_COMMAND, json={"command": "resume"}, headers=_bearer(token)).status_code == 403
    assert _ok(owner.post(COMMAND, json={"command": "resume", "conversation_id": chat}))["paused"] is None


def test_tokens_another_clients_none_or_forged_are_refused(owner):
    _switches(owner)
    chat = _start(owner)
    other_chat = _ok(owner.post("/api/conversations", json={}))["id"]
    token = _new_client(owner, chat, ["observe", "status", "act"], "trusted")
    other = _new_client(owner, other_chat, ["status"], "reader")
    for headers in ({}, _bearer("cdc_" + "x" * 43), _bearer(token[:-2] + "zz"), _bearer("not-a-token"),
                    {"Authorization": token}):
        assert owner.post(CLIENT_COMMAND, json={"command": "status"}, headers=headers).status_code == 401
    as_other = owner.post(CLIENT_COMMAND, json={"command": "act", "arguments": {"action": "key", "keys": "a"}},
                          headers=_bearer(other))
    assert as_other.status_code == 403                                   # its own scopes, never the trusted one's
    assert _ok(owner.post(CLIENT_COMMAND, json={"command": "status"}, headers=_bearer(other)))["chat_id"] == other_chat
    listing = _ok(owner.get(CLIENTS))
    assert {item["name"] for item in listing["clients"]} == {"trusted", "reader"}
    assert token not in owner.get(CLIENTS).text and "token_sha256" not in owner.get(CLIENTS).text
    log_file = owner.app.state.services.settings.paths.data_dir / "desktop_agent" / "desktop_clients.log.jsonl"
    assert token not in log_file.read_text() and log_file.stat().st_mode & 0o777 == 0o600
    assert any(line["outcome"] == "refused 401" for line in listing["log"])
    reader = next(item for item in listing["clients"] if item["name"] == "reader")
    assert _ok(owner.put(f"{CLIENTS}/{reader['id']}", json={"scopes": ["status", "act", "root"]}))["scopes"] == [
        "status", "act"]                                                 # only known scopes, set by the owner
    assert _ok(owner.delete(f"{CLIENTS}/{reader['id']}"))["ok"] is True
    assert owner.post(CLIENT_COMMAND, json={"command": "status"}, headers=_bearer(other)).status_code == 401
    assert owner.delete(f"{CLIENTS}/{reader['id']}").status_code == 404


@pytest.mark.parametrize("peer", [("192.168.1.50", 50000), ("10.0.0.7", 4000), ("testclient", 50000)])
def test_a_peer_that_is_not_the_loopback_is_refused_even_with_a_good_token(isolated_settings, peer):
    from engine.main import create_app

    with _client() as owner:
        _switches(owner)
        chat = _ok(owner.post("/api/conversations", json={}))["id"]
        token = _new_client(owner, chat, ["status"])
    with TestClient(create_app(), client=peer) as remote:
        _switches(remote)
        answer = remote.post(CLIENT_COMMAND, json={"command": "status"}, headers=_bearer(token))
        assert answer.status_code == 403                    # the network gate (not even the local network) or ours
        if peer[0] != "testclient":
            assert "loopback" in answer.json()["detail"]
    _cleanup()


def test_a_forwarded_request_is_refused():
    from types import SimpleNamespace

    from engine.security.auth.access_policy import FORWARDED_SCOPE_KEY
    from engine.tools.desktop import surface_clients

    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), scope={FORWARDED_SCOPE_KEY: True})
    assert surface_clients.peer_refusal(request) == surface_clients.NOT_LOOPBACK
    assert surface_clients.loopback("::ffff:127.0.0.1") and surface_clients.loopback("::1")
    assert not surface_clients.loopback("192.168.1.5") and not surface_clients.loopback("testclient")
