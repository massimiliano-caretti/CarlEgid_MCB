"""
Live checks of three opt-in switches that had no focused test (scripts/trials/trial_opt_in_checks.py), in the real
code in-process (TestClient on create_app(), no engine started), each off and on:

  server.account_required                    on: the interface at THIS computer opens on the sign-in dialog
                                             (/api/config "login_required"); off: it does not; the network always does
  integrations.browser_extension.computer_access
                                             on: the owner's paired extension says so on ping and its turns get
                                             computer access (never full access); a network user's turns never do
  agent_bridge.allow_edits                   on: Claude Code gets the edit tools (never Bash), Codex the workspace-write
                                             sandbox; off: read-only tools and the read-only sandbox

What it cannot show: account_required only changes what the interface opens on; the API at this computer still
answers without a sign-in (by design of the local owner's access).
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)


@pytest.fixture()
def app(standin, isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL):
        yield application


def test_account_required(app):
    settings = app.state.services.settings
    local, lan = TestClient(app, client=LOCAL), TestClient(app, client=LAN)
    seen = {}
    for enabled in (False, True):
        settings.server.account_required = enabled
        seen[enabled] = (local.get("/api/config").json()["access"]["login_required"],
                         lan.get("/api/config").json()["access"]["login_required"],
                         local.get("/api/conversations").status_code)
    assert seen[False] == (False, True, 200)
    assert seen[True] == (True, True, 200)            # the interface asks; the local API itself stays the owner's


def test_browser_extension_computer_access(app):
    services = app.state.services
    turns = []

    async def fake_stream(request, detach_on_disconnect=True):
        turns.append(request)
        yield f'data: {json.dumps({"type": "conversation", "conversation": {"id": request.conversation_id}})}\n\n'
        yield 'data: {"type": "done"}\n\n'

    app.state.chat_runner.stream_turn = fake_stream
    local, lan = TestClient(app, client=LOCAL), TestClient(app, client=LAN)
    owner = {"Authorization": f"Bearer {local.post('/api/integrations/browser-extension/token', json={}).json()['token']}"}
    session = lan.post("/api/auth/register", json={"username": "trialuser", "password": "trial-pass-123-test-passphrase"}).json()
    user_token = lan.post("/api/integrations/browser-extension/token", json={},
                          headers={"Authorization": f"Bearer {session['token']}"}).json()["token"]
    user = {"Authorization": f"Bearer {user_token}"}
    seen = {}
    for enabled in (False, True):
        services.settings.integrations["browser_extension"] = {"enabled": True, "computer_access": enabled}
        ping = local.get("/api/browser/ping", headers=owner).json()["computer_access"]
        local.post("/api/browser/ask", headers=owner, json={"action": "explain", "text": "E = mc^2"})
        mine = turns[-1]
        lan.post("/api/browser/ask", headers=user, json={"action": "explain", "text": "E = mc^2"})
        theirs = turns[-1]
        seen[enabled] = (ping, mine.computer_access, mine.full_access, theirs.computer_access, theirs.restricted)
    services.settings.integrations["browser_extension"] = {}
    assert seen[False] == (False, False, False, False, True)
    assert seen[True] == (True, True, False, False, True)


def test_agent_bridge_allow_edits(standin, tmp_path):
    from engine.integrations.agent_bridge import send

    seen = {}
    for enabled in (False, True):
        settings = SimpleNamespace(agent_bridge=SimpleNamespace(allow_edits=enabled, models={}))
        claude = send.claude_argv("claude", settings, "chat", "c1", False, "")
        codex = send.codex_argv("codex", settings, "chat", "c1", False, tmp_path / "last.txt")
        seen[enabled] = (claude[claude.index("--permission-mode") + 1], claude[claude.index("--allowedTools") + 1],
                         claude[claude.index("--disallowedTools") + 1], codex[codex.index("-c") + 1])
    assert seen[False] == ("dontAsk", send.CLAUDE_READ_TOOLS, "Bash", 'sandbox_mode="read-only"')
    assert seen[True] == ("acceptEdits", send.CLAUDE_EDIT_TOOLS, "Bash", 'sandbox_mode="workspace-write"')
    assert "Bash" not in send.CLAUDE_EDIT_TOOLS                    # never commands, even with edits
