"""
The same chat on the phone (RG-10, integrations.telegram.continue_on_phone, engine/integrations/channels/telegram_phone.py):
"Continue on the phone" binds the open chat to its Telegram topic and streams the turn running on the PC there (the
steps that came before the bind replayed), a reply written there continues the same chat, a reply from anybody else is
never read, later PC turns follow the bind even with the replica switch off, /pc on the phone and "Back to the PC only"
end it, unpairing forgets it, a confidential chat or a chat of another account is never bound, and the switch is off by
default (the route answers 404, the interface's configuration says no). Everything against a fake Bot API.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from engine.agents.runs.turn_broadcast import TurnBroadcast
from engine.core import stream_events
from engine.integrations.channels import outbound
from engine.integrations.channels.manager import ChannelManager
from engine.integrations.channels.telegram_menu import commands
from tests.support.telegram_fake import BotApi, in_topic, paired_bridge, run
from tests.unit.integrations.test_sharing_bridge_batch import LAN, LOCAL, OWNER_TG, STRANGER_TG, FakeRunner


class PhoneRunner(FakeRunner):
    """The chat runner with its running turns (turn_broadcast), as the engine's."""

    def __init__(self):
        super().__init__([{"type": "message_start"}, {"type": "token", "text": "Novembre: 30 euro."}])
        self.broadcasts: dict[str, TurnBroadcast] = {}

    def turn_broadcast(self, conversation_id):
        found = self.broadcasts.get(conversation_id)
        return found if found is not None and not found.finished else None


class PcRequest:
    def __init__(self, message, user_id=None, channel=None, temporary=False, language=None):
        self.message, self.user_id, self.channel, self.temporary, self.language = message, user_id, channel, temporary, language


async def _setup(services, fake, runner, **switches):
    bridge = await paired_bridge(services, fake, runner, continue_on_phone=True, **switches)
    bridge._poller = asyncio.get_running_loop().create_future()          # "running" without polling
    bridge.set_follow(False)                                              # the replica switch off: only the bind streams
    return bridge, ChannelManager(services, adapters=[bridge])


async def _settle(bridge, manager) -> None:
    for _ in range(100):
        await asyncio.sleep(0.01)
        if not bridge.phone._watching and not manager._background and not bridge.replicating:
            return


def _texts(fake: BotApi) -> list[tuple[int | None, str]]:
    return [(body.get("message_thread_id"), body["text"]) for body in fake.of("sendMessage")]


@pytest.fixture(autouse=True)
def _fast_replica(monkeypatch):
    monkeypatch.setattr(outbound, "REPLICA_EDIT_EVERY_S", 0.0)


def test_a_running_pc_turn_streams_to_the_phone_and_a_reply_there_continues_the_same_chat(services):
    fake, runner = BotApi(topics_enabled=True, sidebar=True), PhoneRunner()

    async def scenario():
        bridge, manager = await _setup(services, fake, runner, topics=True)
        chat = services.conversations.create_conversation(title="Bilancio")["id"]
        services.conversations.add_message(chat, "user", "Quanto ho speso?")
        broadcast = runner.broadcasts[chat] = TurnBroadcast(chat, None, coalesce_seconds=0)
        await broadcast.emit(stream_events.tool_call("c1", "read_file", {"path": "/home/max/spese.csv"}))   # before
        status = await bridge.phone.bind(chat, bridge.load_state().owner_user_id)
        assert status["bound"] and status["watching"] and status["available"]
        await asyncio.sleep(0.05)
        await broadcast.emit(stream_events.tool_call("c2", "web_search", {"query": "prezzi"}))
        services.conversations.add_message(chat, "assistant", "Hai speso **42 euro**.")
        broadcast.finish()
        await _settle(bridge, manager)
        thread = bridge.load_state().topics[chat]["thread"]
        assert status["link"].endswith(f"/{thread}")
        await bridge.process_update(in_topic(10, STRANGER_TG, "rispondo io", thread))      # never read
        await bridge.process_update(in_topic(11, OWNER_TG, "E a novembre?", thread))
        return chat, thread

    chat, thread = run(scenario())
    texts = _texts(fake)
    assert {t for t, _ in texts} == {thread}                                # everything in the chat's topic
    assert texts[0][1].startswith("📱") and "Bilancio" in texts[0][1] and "/pc" in texts[0][1]
    assert any("Bilancio" in text and "Quanto ho speso?" in text for _, text in texts[1:])
    assert any("read_file: /home/max/spese.csv" in text for _, text in texts)  # the steps before the bind, replayed
    assert any("42" in text for _, text in texts)                             # the answer
    assert [(r.conversation_id, r.channel) for r in runner.requests] == [(chat, "telegram")]   # the owner's only
    assert texts[-1][1].startswith("Novembre")                                 # answered in the topic
    assert not any(body["chat_id"] == STRANGER_TG for body in fake.of("sendMessage"))


def test_later_pc_turns_follow_the_bind_until_pc_on_the_phone_ends_it(services):
    fake, runner = BotApi(topics_enabled=True, sidebar=True), PhoneRunner()

    async def scenario():
        bridge, manager = await _setup(services, fake, runner, topics=True)
        owner = bridge.load_state().owner_user_id
        chat = services.conversations.create_conversation(title="Piani")["id"]
        status = await bridge.phone.bind(chat, owner)
        assert status["bound"] and not status["watching"]                    # no turn was running
        broadcast = TurnBroadcast(chat, None, coalesce_seconds=0)
        manager.turn_started(chat, PcRequest("Che faccio lunedì?", user_id=owner), broadcast)
        assert manager._background                                            # streamed, replica switch off
        services.conversations.add_message(chat, "user", "Che faccio lunedì?")
        services.conversations.add_message(chat, "assistant", "Lunedì: riposo.")
        broadcast.finish()
        await _settle(bridge, manager)
        state = bridge.load_state()
        state.mirror = True
        bridge.save_state(state)
        before = len(fake.of("sendMessage"))
        manager.turn_finished(chat, PcRequest("x", user_id=owner))
        assert not manager._background and len(fake.of("sendMessage")) == before    # never mirrored twice
        thread = state.topics[chat]["thread"]
        await bridge.process_update(in_topic(20, OWNER_TG, "/pc", thread))
        state = bridge.load_state()
        assert state.phone_chat is None and not bridge.phone.bound(state, chat)
        manager.turn_started(chat, PcRequest("Ancora?", user_id=owner), TurnBroadcast(chat, None))
        return manager

    manager = run(scenario())
    assert not manager._background                                            # no longer streamed
    texts = [text for _, text in _texts(fake)]
    assert any("Lunedì: riposo" in text for text in texts) and "no longer sent here" in texts[-1]


def test_back_to_the_pc_only_stops_the_stream_and_forgets_the_topic(services):
    fake, runner = BotApi(topics_enabled=True, sidebar=True), PhoneRunner()

    async def scenario():
        bridge, manager = await _setup(services, fake, runner, topics=True)
        owner = bridge.load_state().owner_user_id
        chat = services.conversations.create_conversation(title="Lavoro")["id"]
        services.conversations.add_message(chat, "user", "Riassumi")
        runner.broadcasts[chat] = TurnBroadcast(chat, None, coalesce_seconds=0)
        await bridge.phone.bind(chat, owner)
        thread = bridge.load_state().topics[chat]["thread"]
        await asyncio.sleep(0.02)
        status = await bridge.phone.release(chat, owner)
        await asyncio.sleep(0.02)
        state = bridge.load_state()
        assert not status["bound"] and not status["watching"] and not bridge.replicating
        assert state.phone_chat is None and state.conversation_id is None and chat not in state.topics
        assert runner.broadcasts[chat].subscriber_count == 0                  # the stream let go of the turn
        await bridge.process_update(in_topic(30, OWNER_TG, "ciao", thread))   # the old topic: a new chat
        return chat, thread

    chat, thread = run(scenario())
    assert any(t == thread and "went back to the PC" in text for t, text in _texts(fake))
    assert runner.requests[-1].conversation_id != chat


def test_only_the_owner_s_open_chats_are_bound_and_unpairing_forgets_the_bind(services):
    fake, runner = BotApi(topics_enabled=True, sidebar=True), PhoneRunner()

    async def scenario():
        bridge, _ = await _setup(services, fake, runner)
        owner = bridge.load_state().owner_user_id
        chat = services.conversations.create_conversation(title="Salute")["id"]
        with pytest.raises(ValueError, match="does not belong"):
            await bridge.phone.bind(chat, "someone-else")
        bridge._confidential = lambda conversation_id: True
        with pytest.raises(ValueError, match="stays on the PC"):
            await bridge.phone.bind(chat, owner)
        assert not bridge.phone.status(chat, owner)["available"]
        del bridge._confidential
        state = bridge.load_state()
        state.enabled = False
        bridge.save_state(state)
        with pytest.raises(ValueError, match="remote control"):
            await bridge.phone.bind(chat, owner)
        state.enabled = True
        bridge.save_state(state)
        await bridge.phone.bind(chat, owner)                                  # no topics: the private chat itself
        assert fake.of("sendMessage")[-1].get("message_thread_id") is None
        await bridge.unpair()
        assert bridge.load_state().phone_chat is None
        assert ("pc" in [name for name, _ in commands(bridge)]) and "/pc" in bridge.help_text()
        bridge.config = {**bridge.config, "continue_on_phone": False}
        assert "pc" not in [name for name, _ in commands(bridge)] and "/pc" not in bridge.help_text()
        with pytest.raises(ValueError, match="turned off"):
            await bridge.phone.bind(chat, owner)

    run(scenario())


def test_off_by_default_and_the_routes_are_the_owner_s_only(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        assert local.get("/api/config").json()["continue_on_phone"] is False
        chat = local.post("/api/conversations", json={}).json()["id"]
        assert local.get(f"/api/channels/phone/{chat}").status_code == 404     # the switch off: nothing offered
        assert local.put(f"/api/channels/phone/{chat}").status_code == 404
        lan = TestClient(app, client=LAN)
        body = lan.post("/api/auth/register", json={"username": "netphone", "password": "segreta123-test-passphrase"}).json()
        headers = {"Authorization": f"Bearer {body['token']}"}
        assert lan.put(f"/api/channels/phone/{chat}", headers=headers).status_code == 403
        assert lan.get("/api/config", headers=headers).json()["continue_on_phone"] is False
