"""
Remote control through Telegram (the R button and /remote): on / off without losing the pairing, the messages sent
while it was off are skipped, the optional @username of the setup, the route (owner only).
All against a fake Telegram API (httpx.MockTransport).
"""

from __future__ import annotations

import asyncio
import json

import httpx
from fastapi.testclient import TestClient

from tests.unit.integrations.test_sharing_bridge_batch import LAN, LOCAL, OWNER_TG, STRANGER_TG, TOKEN, FakeTelegram, _bridge, _paired, _update


class BacklogTelegram(FakeTelegram):
    """getUpdates with offset=-1 returns the last message sent while the remote control was off."""

    def __init__(self, last_update_id: int | None = None):
        super().__init__()
        self.last_update_id = last_update_id
        self.backlog_asks: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getUpdates"):
            body = json.loads(request.content or b"{}")
            self.backlog_asks.append(body)
            result = [_update(self.last_update_id, OWNER_TG, "delete everything")] if self.last_update_id else []
            return httpx.Response(200, json={"ok": True, "result": result})
        return super().handler(request)


async def _no_polling(bridge):
    async def start():
        bridge._api = bridge._api_factory(TOKEN)
    bridge.start = start


def test_off_keeps_the_pairing_and_on_skips_what_was_sent_meanwhile(services):
    fake = BacklogTelegram(last_update_id=41)

    async def scenario():
        bridge, code = await _paired(services, fake)
        await bridge.process_update(_update(2, OWNER_TG, f"/start {code}"))
        assert bridge.load_state().paired and bridge.load_state().enabled

        status = await bridge.set_active(False)
        state = bridge.load_state()
        assert status["enabled"] is False and status["paired"] is True and state.telegram_user_id == OWNER_TG
        assert not bridge.running

        await _no_polling(bridge)
        status = await bridge.set_active(True)
        state = bridge.load_state()
        assert status["enabled"] is True and state.paired
        assert state.offset == 42                       # message 41 (sent while off) is never run
        assert fake.backlog_asks[-1]["offset"] == -1
        assert "remote control is on" in fake.sent[-1]["text"]

    asyncio.run(scenario())


def test_off_survives_a_restart_and_on_needs_a_pairing(services):
    fake = BacklogTelegram()

    async def scenario():
        bridge = _bridge(services, fake)
        bridge.tokens.save(TOKEN)
        try:
            await bridge.set_active(True)
            raise AssertionError("switched on without a paired account")
        except ValueError as exc:
            assert "Pair" in str(exc)
        bridge, code = await _paired(services, fake)
        await bridge.process_update(_update(2, OWNER_TG, f"/start {code}"))
        await bridge.set_active(False)
        restarted = _bridge(services, fake)
        started = []

        async def start():
            started.append(True)
        restarted.start = start
        await restarted.start_if_configured()
        assert started == []                            # off stays off after a restart

    asyncio.run(scenario())


def test_the_username_of_the_setup_is_the_only_one_that_can_pair(services):
    fake = FakeTelegram()

    async def scenario():
        bridge = _bridge(services, fake)
        status = await bridge.configure(TOKEN, {"username": "@Max_Owner"})
        assert status["expected_username"] == "max_owner" and status["bot_username"] == "carlegid_test_bot"
        try:
            await bridge.configure(None, {"username": "x"})
            raise AssertionError("accepted an invalid username")
        except ValueError:
            pass
        await _no_polling(bridge)
        code = await bridge.begin_pairing(None)
        stranger = _update(1, STRANGER_TG, f"/start {code}")
        stranger["message"]["from"]["username"] = "somebody_else"
        await bridge.process_update(stranger)
        assert not bridge.load_state().paired and fake.sent == []
        owner = _update(2, OWNER_TG, f"/start {code.replace('-', '')}")       # the deep link sends the code without "-"
        owner["message"]["from"]["username"] = "Max_Owner"
        await bridge.process_update(owner)
        assert bridge.load_state().telegram_user_id == OWNER_TG

    asyncio.run(scenario())


def test_the_active_route_is_owner_only(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        lan = TestClient(app, client=LAN)
        body = lan.post("/api/auth/register", json={"username": "netuser", "password": "segreta123-test-passphrase"}).json()
        headers = {"Authorization": f"Bearer {body['token']}"}
        assert lan.put("/api/channels/telegram/active", json={"on": False}, headers=headers).status_code == 403
        assert local.put("/api/channels/telegram/active", json={"on": False}).json()["enabled"] is False
        assert local.put("/api/channels/telegram/active", json={"on": True}).status_code == 400       # nothing paired
        assert local.put("/api/channels/nowhere/active", json={"on": True}).status_code == 404


def test_long_polls_use_a_fresh_connection_and_a_working_poll_clears_the_error(services):
    seen: list[httpx.Request] = []

    class Polls(FakeTelegram):
        def handler(self, request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/getUpdates"):
                seen.append(request)
                return httpx.Response(200, json={"ok": True, "result": []})
            return super().handler(request)

    async def scenario():
        bridge, code = await _paired(services, Polls())
        state = bridge.load_state()
        state.last_error = "ReadTimeout: "
        bridge.save_state(state)
        polls = 0

        async def fetch(state):
            nonlocal polls
            polls += 1
            if polls > 1:
                raise asyncio.CancelledError
            return await bridge._api.get_updates(state.offset, 0)
        bridge.fetch = fetch
        try:
            await bridge._poll_loop()
        except asyncio.CancelledError:
            pass

    asyncio.run(scenario())
    assert seen and seen[0].headers.get("connection") == "close"
    from engine.integrations.telegram_bridge import TelegramBridge
    assert TelegramBridge(services).load_state().last_error == ""


# ---------------------------------------------------------------------------
# Live replica of the PC chat
# ---------------------------------------------------------------------------

class EditingTelegram(FakeTelegram):
    """Records the edits of the status message too."""

    def __init__(self):
        super().__init__()
        self.edits: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/editMessageText"):
            self.edits.append(json.loads(request.content))
            return httpx.Response(200, json={"ok": True, "result": True})
        return super().handler(request)


class PcRequest:
    def __init__(self, message, user_id=None, channel=None, temporary=False, language="it"):
        self.message, self.user_id, self.channel, self.temporary, self.language = message, user_id, channel, temporary, language


async def _replica_bridge(services, fake):
    from engine.integrations.channels.manager import ChannelManager

    bridge, code = await _paired(services, fake)
    await bridge.process_update(_update(2, OWNER_TG, f"/start {code}"))
    bridge._poller = asyncio.get_running_loop().create_future()          # "running" without polling
    return bridge, ChannelManager(services, adapters=[bridge])


def test_a_pc_turn_is_replicated_live_and_the_channel_follows_that_chat(services, monkeypatch):
    from engine.agents.runs.turn_broadcast import TurnBroadcast
    from engine.core import stream_events
    from engine.core.i18n import msg
    from engine.integrations.channels import outbound

    monkeypatch.setattr(outbound, "REPLICA_EDIT_EVERY_S", 0.0)          # read by the live replica (outbound.py)
    fake = EditingTelegram()

    async def scenario():
        bridge, manager = await _replica_bridge(services, fake)
        assert bridge.load_state().follow_pc is True                         # on by default for Telegram
        chat = services.conversations.create_conversation(title="Bilancio")
        broadcast = TurnBroadcast(chat["id"], None, coalesce_seconds=0)
        sent_before = len(fake.sent)
        manager.turn_started(chat["id"], PcRequest("Quanto ho speso?"), broadcast)
        assert broadcast.subscriber_count == 0                               # the replica does not count as watching
        assert bridge.load_state().conversation_id == chat["id"]             # Telegram now continues this chat
        await asyncio.sleep(0)
        await broadcast.emit(stream_events.tool_call("c1", "read_file", {"path": "/home/max/spese.csv"}))
        await broadcast.emit(stream_events.status(msg("Reading page: {url}", url="https://example.org")))
        await broadcast.emit(stream_events.permission_request("r1", "run_command", {}, msg("Run a command")))
        services.conversations.add_message(chat["id"], "user", "Quanto ho speso?")
        services.conversations.add_message(chat["id"], "assistant", "Hai speso **42 €**.")
        broadcast.finish()
        for _ in range(50):
            await asyncio.sleep(0.01)
            if not manager._background:
                break
        return sent_before

    sent_before = asyncio.run(scenario())
    texts = [m["text"] for m in fake.sent[sent_before:]]
    assert texts[0].startswith("💻 Sul PC (Bilancio):") and texts[0].endswith("Quanto ho speso?")
    assert any(t.startswith("⏳ CarlEgid sta lavorando") for t in texts)
    assert any("🔧 read_file: /home/max/spese.csv" in e["text"] for e in fake.edits + fake.sent[sent_before:])
    assert any(t.startswith("⚠️ In attesa della tua approvazione sul PC") for t in texts)
    assert fake.edits[-1]["text"].startswith("✅ Fatto in")
    assert "42" in texts[-1]                                                 # the final answer


def test_a_replica_that_falls_behind_reloads_the_turn_without_repeating_itself(services, monkeypatch):
    from engine.agents.runs import turn_broadcast
    from engine.core import stream_events
    from engine.integrations.channels import outbound

    monkeypatch.setattr(outbound, "REPLICA_EDIT_EVERY_S", 0.0)
    monkeypatch.setattr(turn_broadcast, "MAX_QUEUED_EVENTS", 2)                # AR-19: a tiny queue overflows at once
    fake = EditingTelegram()

    async def scenario():
        bridge, manager = await _replica_bridge(services, fake)
        chat = services.conversations.create_conversation(title="Bilancio")
        broadcast = turn_broadcast.TurnBroadcast(chat["id"], None, coalesce_seconds=0)
        manager.turn_started(chat["id"], PcRequest("Quanto ho speso?"), broadcast)
        await broadcast.emit(stream_events.permission_request("r1", "run_command", {}, "Run a command"))
        for _ in range(20):
            await asyncio.sleep(0.01)                                       # the replica announces it
        for index in range(6):                                              # no read in between: a resync
            await broadcast.emit(stream_events.tool_call(f"c{index}", "read_file", {"path": f"/tmp/f{index}"}))
        services.conversations.add_message(chat["id"], "assistant", "Fatto.")
        broadcast.finish()
        for _ in range(50):
            await asyncio.sleep(0.01)
            if not manager._background:
                break

    asyncio.run(scenario())
    texts = [m["text"] for m in fake.sent]
    assert sum(t.startswith("⚠️ In attesa della tua approvazione sul PC") for t in texts) == 1
    board = fake.edits[-1]["text"]
    assert board.startswith("✅ Fatto in") and board.count("/tmp/f0") == 1    # steps rebuilt from the replay once


def test_turns_of_other_accounts_channels_and_temporary_chats_are_not_replicated(services):
    from engine.agents.runs.turn_broadcast import TurnBroadcast

    fake = EditingTelegram()

    async def scenario():
        bridge, manager = await _replica_bridge(services, fake)
        chat = services.conversations.create_conversation(title="Altro")
        bound = bridge.load_state().conversation_id
        for request in (PcRequest("hi", user_id="someone-else"), PcRequest("hi", channel="telegram"),
                        PcRequest("hi", temporary=True)):
            manager.turn_started(chat["id"], request, TurnBroadcast(chat["id"], None))
        assert not manager._background and bridge.load_state().conversation_id == bound
        bridge.set_follow(False)
        manager.turn_started(chat["id"], PcRequest("hi"), TurnBroadcast(chat["id"], None))
        assert not manager._background

    asyncio.run(scenario())


def test_the_follow_route_is_owner_only(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        lan = TestClient(app, client=LAN)
        body = lan.post("/api/auth/register", json={"username": "netuser2", "password": "segreta123-test-passphrase"}).json()
        headers = {"Authorization": f"Bearer {body['token']}"}
        assert lan.put("/api/channels/telegram/follow", json={"on": False}, headers=headers).status_code == 403
        assert local.put("/api/channels/telegram/follow", json={"on": False}).json()["follow_pc"] is False
        assert local.put("/api/channels/telegram/follow", json={"on": True}).json()["follow_pc"] is True


def test_a_chat_that_becomes_confidential_halfway_stops_the_replica_at_once(services, monkeypatch):
    """Checked before each status edit and permission message, not only at the start and end (review 2026-10-29)."""
    from engine.agents.runs.turn_broadcast import TurnBroadcast
    from engine.core import stream_events
    from engine.core.i18n import localized, msg
    from engine.integrations.channels import outbound

    monkeypatch.setattr(outbound, "REPLICA_EDIT_EVERY_S", 0.0)
    fake = EditingTelegram()
    marked = {"on": False}

    async def scenario():
        bridge, manager = await _replica_bridge(services, fake)
        bridge._confidential = lambda conversation_id: marked["on"]
        chat = services.conversations.create_conversation(title="Visita")
        broadcast = TurnBroadcast(chat["id"], None, coalesce_seconds=0)
        sent_before = len(fake.sent)
        manager.turn_started(chat["id"], PcRequest("Referto?"), broadcast)
        await asyncio.sleep(0)
        await broadcast.emit(stream_events.tool_call("c1", "read_file", {"path": "/home/max/note.txt"}))
        await asyncio.sleep(0.05)
        marked["on"] = True                                                 # the turn read health data
        await broadcast.emit(stream_events.tool_call("c2", "read_file", {"path": "/home/max/referto_hiv.pdf"}))
        await broadcast.emit(stream_events.permission_request("r1", "run_command", {}, msg("Send referto_hiv.pdf")))
        services.conversations.add_message(chat["id"], "assistant", "Il referto dice...")
        broadcast.finish()
        for _ in range(50):
            await asyncio.sleep(0.01)
            if not manager._background:
                break
        return sent_before

    sent_before = asyncio.run(scenario())
    shown = [m["text"] for m in fake.sent[sent_before:]] + [e["text"] for e in fake.edits]
    assert not any("referto_hiv" in text or "Il referto" in text for text in shown)
    notice = localized(outbound.withheld_notice(), "it")
    assert fake.edits[-1]["text"] == notice and fake.sent[-1]["text"] == notice
