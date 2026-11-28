"""
Online access of the domain agents (engine/domains/framework/online.py):

  - a service without consent is only declared (status line), never asked;
  - a consent service asks ONCE through the permission dialog (tool "online:<key>", the "online" payload), also with
    full access on; the decision is remembered with its scope: allow_once (this call), allow_always (this chat),
    allow_hour (a time window that expires), allow_scope (always: survives a restart); deny = nothing sent;
  - a turn nobody can answer (automation, channel) is refused without a dialog unless a grant exists;
  - revoke removes every grant of the service (permanent, window, chat) and the next use asks again;
  - Settings: the grants route lists them and DELETE revokes them (owner only);
  - through a delegated run of the sample agent, its tool asks the consent and goes on.
"""

from __future__ import annotations

import asyncio
import json

from fastapi.testclient import TestClient

from tests.support.samples.domain_agent_sample import SKY_CLOUD, WEATHER


def _context(services, conversation_id="chat-1", interactive=True, user_id=None, model_name="m"):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    context = ToolContext(conversation_id=conversation_id, model_name=model_name, services=services, emit=emit,
                          interactive=interactive, user_id=user_id)
    return context, events


def _ensure(services, context, events, decision=None, service=SKY_CLOUD):
    """ensure_online with the user answering `decision` to the dialog (None = no dialog expected)."""
    from engine.domains.framework.online import ensure_online

    async def scenario():
        task = asyncio.create_task(ensure_online(context, service, "a chart"))
        for _ in range(200):
            await asyncio.sleep(0)
            asked = [e for e in events if e.type == "permission_request" and not e.data.get("_answered")]
            if asked:
                asked[0].data["_answered"] = True
                assert decision is not None, "unexpected dialog"
                services.permissions.resolve(asked[0].data["request_id"], decision)
            if task.done():
                break
        return await task
    return asyncio.run(scenario())


def _dialogs(events):
    return [e for e in events if e.type == "permission_request"]


def test_service_without_consent_is_only_declared(services):
    context, events = _context(services)
    assert _ensure(services, context, events, service=WEATHER) == ""
    assert not _dialogs(events)
    assert any(e.type == "status" and "SkyWeather" in json.dumps(e.data) for e in events)


def test_ask_once_and_remember_permanent_grant(services, isolated_settings):
    from engine.domains.framework.online import OnlineConsentStore

    services.permissions.set_full_access("chat-1", True)                         # full access never answers it
    context, events = _context(services)
    assert _ensure(services, context, events, "allow_scope") == ""
    dialog = _dialogs(events)
    assert len(dialog) == 1 and dialog[0].data["tool"] == "online:skycloud"
    assert dialog[0].data["online"] == {"service": "skycloud", "label": "SkyCloud (test service)", "window_hours": 1.0}
    assert "SkyCloud (test service) is an online service" in dialog[0].data["summary"]
    other, other_events = _context(services, "chat-2")
    assert _ensure(services, other, other_events) == "" and not _dialogs(other_events)   # every chat
    reloaded = OnlineConsentStore(services.settings.paths.data_dir / "online_consents.json")
    assert reloaded.granted(None, "chat-9", "skycloud").scope == "always"        # survives a restart


def test_chat_once_window_and_deny(services, monkeypatch):
    from engine.domains.framework import online

    context, events = _context(services)
    assert _ensure(services, context, events, "allow_always") == ""             # this chat
    assert _ensure(services, context, events) == "" and len(_dialogs(events)) == 1
    other, other_events = _context(services, "chat-2")
    assert _ensure(services, other, other_events, "allow_once") == ""            # this call only
    assert _ensure(services, other, other_events, "allow_once") == "" and len(_dialogs(other_events)) == 2
    third, third_events = _context(services, "chat-3")
    services.settings.agent.online_consent_window_hours = 2
    assert _ensure(services, third, third_events, "allow_hour") == ""
    assert _dialogs(third_events)[0].data["online"]["window_hours"] == 2.0
    grant = services.online_consents.granted(None, "chat-4", "skycloud")
    assert grant.scope == "window" and 7100 < grant.expires_at - grant.granted_at < 7300
    later = grant.expires_at + 1
    monkeypatch.setattr(online.time, "time", lambda: later)
    assert services.online_consents.granted(None, "chat-4", "skycloud") is None  # the window is over
    fourth, fourth_events = _context(services, "chat-4")
    refusal = _ensure(services, fourth, fourth_events, "deny")
    assert refusal.startswith("The user did not allow SkyCloud") and "Nothing was sent" in refusal


def test_unattended_turn_refused_without_dialog(services):
    context, events = _context(services, interactive=False)
    refusal = _ensure(services, context, events)
    assert "has not allowed it yet" in refusal and not _dialogs(events)
    services.online_consents.grant(None, "x", SKY_CLOUD, "always")
    assert _ensure(services, context, events) == ""                              # a permanent OK covers it


def test_revoke_asks_again_and_users_are_separate(services):
    context, events = _context(services, user_id="u1")
    assert _ensure(services, context, events, "allow_scope") == ""
    assert _ensure(services, context, events) == ""
    store = services.online_consents
    assert store.granted("u2", "chat-1", "skycloud") is None                     # another user: not covered
    assert [g["scope"] for g in store.list("u1")] == ["always"]
    assert store.revoke("u1", "skycloud") and not store.revoke("u1", "skycloud")
    assert _ensure(services, context, events, "allow_always") == "" and len(_dialogs(events)) == 2
    assert store.revoke("u1", "skycloud") and store.list("u1") == []             # chat grants revoked too


def test_settings_route_lists_and_revokes(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        services = app.state.services
        services.online_consents.grant(None, "c", SKY_CLOUD, "always")
        listed = local.get("/api/permission-rules/grants").json()
        assert [(g["service"], g["scope"]) for g in listed["online"]] == [("skycloud", "always")]
        network = TestClient(app, client=("192.168.1.50", 50000))
        assert network.delete("/api/permission-rules/online/skycloud").status_code in (401, 403)
        assert local.delete("/api/permission-rules/online/skycloud").status_code == 200
        assert local.delete("/api/permission-rules/online/skycloud").status_code == 404
        assert local.get("/api/permission-rules/grants").json()["online"] == []


def test_delegated_run_asks_the_consent_through_its_tool(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry
    from engine.agents.specialists.specialist_runner import run_specialist
    from tests.support.samples.domain_agent_sample import AGENT
    from tests.unit.agents.chat.test_agents_turns import setup
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call

    registry.register(AGENT)
    try:
        project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
        registry.install(services)                                               # sky_chart: "auto" policy
        context, events = _context(services, model_name=MODEL)
        fake.scripts = [call("sky_chart", constellation="Orion", online=True),
                        {"message": {"content": "Chart ready."}, "done": True}]

        async def scenario():
            task = asyncio.create_task(run_specialist("skywatch", "chart of orion from the cloud", context))
            while not task.done():
                await asyncio.sleep(0.01)
                for event in _dialogs(events):
                    if not event.data.get("_answered"):
                        event.data["_answered"] = True
                        services.permissions.resolve(event.data["request_id"], "allow_always")
            return await task

        report, _ = asyncio.run(scenario())
        assert report == "Chart ready."
        assert [e.data["tool"] for e in _dialogs(events)] == ["online:skycloud"]
        assert "chart of Orion: 7 stars" in json.dumps(seen[-1]["messages"])
        assert services.online_consents.granted(None, "chat-1", "skycloud").scope == "chat"
    finally:
        registry.unregister(AGENT.name)
