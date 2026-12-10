"""
The Slack channel (engine/integrations/channels/slack.py) with a fake Web API (httpx MockTransport) and a fake
Socket Mode client, no network:

  - configure: the bot token checked with auth.test and stored protected, never shown; the listed channels kept;
  - polling: only messages from the start on, pairing in a direct chat, the cursor advances;
  - the pairing code expires by the channel's clock (the one that set its expiry), never by the wall clock;
  - tasks: the bot's <@mention> read as @carlegid, an allow-listed sender's task answered in the message's thread
    with an edited status, a stranger and other bots ignored, files uploaded with Slack's external upload flow;
  - Socket Mode through a fake SDK client: events delivered once (message + app_mention of the same post);
  - Socket Mode needs the SDK: without it the channel polls and the doctor says how to get instant messages;
  - revoked credentials stop the polling.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
import time
from urllib.parse import parse_qs

import httpx
import pytest

from engine.integrations.channels.slack import SlackApi, SlackChannel
from tests.support.channel_tasks import ScriptedRunner, idle, tasks_on

BOT_TOKEN = "xoxb-1234567890-abcdefghijkl"
OWNER, STRANGER, ANNA, BOT = "U0OWNER", "U0EVIL", "U0ANNA", "U0BOT"
DM, OPS = "D0DIRECT", "C0OPS12345"
NOW = time.time()                      # the channel starts now: Slack timestamps are seconds


def ts(offset: float) -> str:
    return f"{NOW + offset:.6f}"


class FakeSlack:
    def __init__(self):
        self.history: dict[str, list[dict]] = {DM: [], OPS: []}
        self.posted: list[dict] = []
        self.updates: list[dict] = []
        self.uploads: list[bytes] = []
        self.completed: list[dict] = []
        self.revoked = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "files.slack.com":
            self.uploads.append(request.content)
            return httpx.Response(200, text="OK")
        assert request.headers["authorization"] == f"Bearer {BOT_TOKEN}"
        method = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content) if request.content and request.method == "POST" else {}
        query = {k: v[0] for k, v in parse_qs(request.url.query.decode()).items()}
        if self.revoked:
            return httpx.Response(200, json={"ok": False, "error": "token_revoked"})
        if method == "auth.test":
            return httpx.Response(200, json={"ok": True, "user": "carlegid", "user_id": BOT, "team": "Acme"})
        if method == "conversations.list":
            return httpx.Response(200, json={"ok": True, "channels": [{"id": DM}]})
        if method == "conversations.history":
            oldest = float(query["oldest"])
            found = [m for m in self.history[query["channel"]] if float(m["ts"]) > oldest]
            return httpx.Response(200, json={"ok": True, "messages": list(reversed(found))})
        if method == "chat.postMessage":
            self.posted.append(body)
            return httpx.Response(200, json={"ok": True, "ts": f"9{len(self.posted)}.0"})
        if method == "chat.update":
            self.updates.append(body)
            return httpx.Response(200, json={"ok": True})
        if method == "files.getUploadURLExternal":
            return httpx.Response(200, json={"ok": True, "upload_url": "https://files.slack.com/upload/v1/abc",
                                             "file_id": "F1"})
        if method == "files.completeUploadExternal":
            self.completed.append(body)
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(200, json={"ok": False, "error": "unknown_method"})


def _slack(services, fake, runner=None, socket_factory=None):
    async def no_wait(seconds):
        return None

    channel = SlackChannel(services, runner, socket_factory=socket_factory, clock=lambda: NOW, sleep=no_wait,
                           api_factory=lambda token: SlackApi(token, api_base="https://fake.slack/api",
                                                              transport=httpx.MockTransport(fake.handler)))
    channel.config = {**channel.config, "max_messages_per_minute": 100}
    return channel


def _post(channel_id, user, text, ts, **extra):
    return {"type": "message", "user": user, "text": text, "ts": ts, **extra}


async def _poll_once(channel):
    for update in await channel.fetch(channel.load_state()):
        await channel.process_update(update)


def test_configure_pair_by_direct_message_and_tasks_in_threads(services, monkeypatch):
    monkeypatch.delenv("CARLEGID_SLACK_APP_TOKEN", raising=False)
    fake = FakeSlack()
    runner = ScriptedRunner(services, events=[{"type": "tool_call", "name": "grep", "arguments": {"pattern": "TODO"}}])

    async def scenario():
        channel = _slack(services, fake, runner)
        with pytest.raises(ValueError):
            await channel.configure("not-a-token", {})
        status = await channel.configure(BOT_TOKEN, {"channels": f"{OPS}, junk"})
        assert status["configured"] and status["account_name"] == "carlegid" and status["transport"] == "polling"
        assert status["options"] == {"channels": OPS} and BOT_TOKEN not in json.dumps(status)
        assert stat.S_IMODE(os.stat(channel.tokens.path).st_mode) == 0o600
        channel.start = channel.open                                       # no poller: rounds driven by the test
        fake.history[DM].append(_post(DM, OWNER, "old message", ts(-100)))        # before the start: never read
        code = await channel.begin_pairing(None)
        fake.history[DM].append(_post(DM, STRANGER, "WRONG-CODE", ts(1)))
        fake.history[DM].append(_post(DM, OWNER, code, ts(2)))
        await _poll_once(channel)
        state = channel.load_state()
        assert state.peer_id == OWNER and state.address == DM and "Paired" in fake.posted[-1]["text"]
        assert json.loads(state.cursor)[DM] == ts(2)
        tasks_on(channel, allowed_senders=[ANNA])
        fake.history[OPS] += [_post(OPS, STRANGER, f"<@{BOT}> drop the database", ts(3)),
                              _post(OPS, ANNA, "hi", ts(4), bot_id="B1"),               # a bot: ignored
                              _post(OPS, ANNA, f"<@{BOT}> find the TODOs", ts(5))]
        await _poll_once(channel)
        await idle(channel)

    asyncio.run(scenario())
    assert len(runner.requests) == 1 and runner.requests[0].message.endswith("find the TODOs")
    thread = [p for p in fake.posted if p["channel"] == OPS]
    assert thread and all(p["thread_ts"] == ts(5) for p in thread)          # every answer in the post's thread
    assert any("🔧 grep: TODO" in p["text"] for p in thread) and thread[-1]["text"].endswith("\n\nDone: the tests pass.")
    assert thread[-1]["text"].startswith("You are talking to CarlEgid, an AI system")   # LC-2: a shared thread
    assert fake.updates and fake.updates[-1]["text"].startswith("✅ Done")       # the edited status


def test_the_pairing_code_expires_by_the_channel_clock_not_the_wall_clock(services, monkeypatch):
    from engine.integrations.channels.common import PAIRING_TTL_S

    fake, now = FakeSlack(), [NOW]
    monkeypatch.setattr(time, "time", lambda: NOW + PAIRING_TTL_S + 60)    # the wall clock is past the expiry

    async def scenario():
        channel = _slack(services, fake)
        channel._clock = lambda: now[0]
        await channel.configure(BOT_TOKEN, {})
        channel.start = channel.open
        await channel.begin_pairing(None)
        pending = channel.status()["pairing_pending"]
        now[0] = NOW + PAIRING_TTL_S + 1                                    # the channel's clock past it
        await channel.close()
        return pending, channel.status()["pairing_pending"]

    assert asyncio.run(scenario()) == (True, False)


def test_files_are_uploaded_into_the_thread(services, tmp_path):
    from engine.integrations.channels.cards import OutgoingFile

    fake = FakeSlack()
    report = tmp_path / "report.txt"
    report.write_text("all good")

    async def scenario():
        channel = _slack(services, fake)
        await channel.configure(BOT_TOKEN, {})
        await channel.open()
        await channel.send_file(f"{OPS}/{ts(5)}", OutgoingFile(report, "report.txt", "text/plain", 8))
        await channel.close()

    asyncio.run(scenario())
    assert fake.uploads == [b"all good"]
    assert fake.completed == [{"files": [{"id": "F1", "title": "report.txt"}], "channel_id": OPS, "thread_ts": ts(5)}]


class FakeSocket:
    def __init__(self, on_event, events):
        self.on_event, self.events, self.closed = on_event, events, False

    async def connect(self):
        for event in self.events:
            await self.on_event(event)

    async def close(self):
        self.closed = True


def test_socket_mode_delivers_each_post_once(services, monkeypatch):
    monkeypatch.setenv("CARLEGID_SLACK_APP_TOKEN", "xapp-1-A0123456789-abcdef")
    fake, runner, sockets = FakeSlack(), ScriptedRunner(services), []
    post = {"type": "message", "channel": OPS, "channel_type": "channel", "user": OWNER, "text": f"<@{BOT}> lint", "ts": "5.0"}

    async def factory(app_token, bot_token, on_event):
        assert app_token.startswith("xapp-") and bot_token == BOT_TOKEN
        sockets.append(FakeSocket(on_event, [post, dict(post, type="app_mention")]))
        return sockets[-1]

    async def scenario():
        channel = _slack(services, fake, runner, socket_factory=factory)
        await channel.configure(BOT_TOKEN, {})
        assert channel.status()["transport"] == "socket_mode"
        await channel.open()
        state = channel.load_state()
        state.enabled, state.peer_id, state.address = True, OWNER, DM
        channel.save_state(state)
        tasks_on(channel)
        for _ in range(2):
            for update in await channel.fetch(channel.load_state()):
                await channel.process_update(update)
        await idle(channel)
        await channel.close()

    asyncio.run(scenario())
    assert len(runner.requests) == 1 and sockets[0].closed


def test_without_the_sdk_socket_mode_falls_back_to_polling(services, monkeypatch):
    import engine.integrations.channels.slack as slack

    monkeypatch.setenv("CARLEGID_SLACK_APP_TOKEN", "xapp-1-A0123456789-abcdef")
    monkeypatch.setattr(slack, "sdk_installed", lambda: False)
    channel = _slack(services, FakeSlack())
    asyncio.run(channel.configure(BOT_TOKEN, {}))
    status = channel.status()
    assert status["transport"] == "polling" and "slack_sdk" in status["doctor_notice"]


def test_revoked_credentials_stop_the_polling(services):
    from engine.integrations.channels.common import ChannelApiError

    fake = FakeSlack()

    async def scenario():
        channel = _slack(services, fake)
        await channel.configure(BOT_TOKEN, {})
        await channel.open()
        fake.revoked = True
        with pytest.raises(ChannelApiError) as raised:
            await channel.fetch(channel.load_state())
        await channel.close()
        return raised.value

    error = asyncio.run(scenario())
    assert error.fatal and error.status_code == 401
