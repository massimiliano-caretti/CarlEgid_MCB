"""
The visible AI disclosure for the network users (GR11, the owner's answer of 2026-10-14; EU AI Act
Art. 50(1)): /api/config tells the interface to show it to a network user only (never to the owner, on this computer
or with an admin account), behind server.network_ai_disclosure (on by default); a messaging channel paired with an
account that is not the owner's starts the first answer of a chat with the notice, translated; the owner's channel
answers are unchanged.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.core.settings.root import ServerSettings
from engine.integrations.channels.base import ChannelState
from engine.security.auth import ai_disclosure
from tests.unit.integrations.channels.test_channels import FakeDiscord, FakeRunner, _discord

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
NOTICE = ai_disclosure.SYSTEM_NOTICE                              # the Entity, CarlEgid, speaks


def _services(answers: int | None, on: bool = True):
    def list_messages(conversation_id):
        if answers is None:
            raise RuntimeError("database not reachable")
        return [{"role": "user"}, *({"role": "assistant"} for _ in range(answers))]

    return SimpleNamespace(settings=SimpleNamespace(server=ServerSettings(network_ai_disclosure=on)),
                           conversations=SimpleNamespace(list_messages=list_messages))


def test_on_by_default_and_only_for_network_users():
    assert ServerSettings().network_ai_disclosure is True
    on = SimpleNamespace(server=ServerSettings())
    assert ai_disclosure.shown_to(on, owner=False) is True
    assert ai_disclosure.shown_to(on, owner=True) is False
    assert ai_disclosure.shown_to(SimpleNamespace(server=ServerSettings(network_ai_disclosure=False)), False) is False
    assert ai_disclosure.enabled(SimpleNamespace()) is True                  # no setting at all: the legal default


def test_the_first_channel_answer_to_a_network_user_carries_the_notice():
    first = ai_disclosure.channel_answer(_services(1), "c1", "Hello.", owner=False, language=None)
    assert first == f"{NOTICE}\n\nHello."
    assert ai_disclosure.channel_answer(_services(0), "c1", "Hello.", False, None).startswith(NOTICE)
    assert ai_disclosure.channel_answer(_services(None), "c1", "Hello.", False, None).startswith(NOTICE)
    assert ai_disclosure.channel_answer(_services(2), "c1", "Hello.", False, None) == "Hello."          # told once
    assert ai_disclosure.channel_answer(_services(1), "c1", "Hello.", True, None) == "Hello."           # the owner
    assert ai_disclosure.channel_answer(_services(1, on=False), "c1", "Hello.", False, None) == "Hello."


def test_the_notice_is_translated_in_the_channels_language():
    italian = ai_disclosure.channel_answer(_services(1), "c1", "Ciao.", False, "it-IT")
    assert italian.endswith("\n\nCiao.") and not italian.startswith("You are talking")
    assert "Stai parlando con CarlEgid, un sistema" in italian


def _channel_turn(services, owner_user_id):
    runner = FakeRunner([{"type": "message_start"}, {"type": "token", "text": "Done."}])
    channel, _ = _discord(services, FakeDiscord(), runner, [])
    return asyncio.run(channel.run_turn("c1", "hi", [], ChannelState(owner_user_id=owner_user_id)))


def test_a_channel_paired_with_a_network_account_discloses_and_the_owners_does_not(services):
    member = services.users.register("mario", "password123-test-passphrase")                   # role "user": a network user
    assert _channel_turn(services, member["id"]) == f"{NOTICE}\n\nDone."
    assert _channel_turn(services, None) == "Done."                              # the owner (guest): unchanged
    admin = services.users.register("boss", "password123-test-passphrase", role="admin")
    assert _channel_turn(services, admin["id"]) == "Done."
    services.settings.server.network_ai_disclosure = False
    assert _channel_turn(services, member["id"]) == "Done."


@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL):
        yield application


def test_the_interface_config_asks_for_the_notice_for_network_users_only(app):
    lan, local = TestClient(app, client=LAN), TestClient(app, client=LOCAL)
    assert lan.get("/api/config").json()["access"]["ai_disclosure"] is True
    assert local.get("/api/config").json()["access"]["ai_disclosure"] is False
    owner = local.post("/api/auth/register", json={"username": "padrone", "password": "segreta123-test-passphrase"}).json()
    headers = {"Authorization": f"Bearer {owner['token']}"}
    assert lan.get("/api/config", headers=headers).json()["access"]["ai_disclosure"] is False   # admin = owner
    app.state.services.settings.server.network_ai_disclosure = False
    assert lan.get("/api/config").json()["access"]["ai_disclosure"] is False
