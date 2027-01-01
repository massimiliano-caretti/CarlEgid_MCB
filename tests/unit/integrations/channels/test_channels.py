"""
Tests of the remote channel framework (engine/integrations/channels) with fake transports (no real network):

  - common layer: pairing code, owner only, groups ignored, restricted turns, commands (/new /chats /continue
    /mirror), rate limit, cards rendered per channel (text fallback, files), credentials stored protected;
  - Discord: Gateway handshake (hello, identify with the DM intent, heartbeat), DMs only, CDN-only downloads,
    multipart uploads, fatal close codes;
  - Matrix: first sync skips history, invitations joined only while pairing, DM room only, encrypted rooms explained,
    media upload / download;
  - Signal: signal-cli detection and its command lines (receive / send --attachment), attachments only from its folder;
  - email: IMAP polling (headers first, only mails for CarlEgid read), subject tag pairing, DKIM / DMARC check,
    quoted text stripped, threaded replies by SMTP with attachments, password only from the environment;
  - routes: owner only, every channel listed, binding to a chat of the owner.
"""

from __future__ import annotations

import asyncio
import email
import email.policy
import json
import os
import stat
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)


class FakeRunner:
    def __init__(self, events=None):
        self.requests = []
        self.events = events or [{"type": "message_start"}, {"type": "token", "text": "**Done**: here it is."}]

    def validate(self, request):
        pass

    async def stream_turn(self, request):
        self.requests.append(request)
        for event in self.events:
            yield f"data: {json.dumps(event)}\n\n"
        yield 'data: {"type": "done"}\n\n'


async def _no_polling_start(adapter):
    async def start():
        await adapter.open()
    adapter.start = start


# --------------------------------------------------------------------------- #
# Cards per channel capability
# --------------------------------------------------------------------------- #

def test_cards_render_as_text_or_files(tmp_path):
    from engine.integrations.channels.cards import location_card, render_cards, sanitize_user_cards

    image = tmp_path / "cat.png"
    image.write_bytes(b"\x89PNG" + b"0" * 100)
    attachments = [
        {"id": "1", "kind": "sources", "items": [{"n": 1, "title": "Docs", "url": "https://example.org/a"},
                                                 {"n": 2, "title": "bad", "url": "javascript:alert(1)"}]},
        {"id": "2", "kind": "suggestions", "options": ["Tell me more", "Show an example"]},
        {"id": "3", "kind": "todos", "items": [{"id": "a", "text": "step one", "status": "done"},
                                               {"id": "b", "text": "step two", "status": "pending"}]},
        {"id": "4", "kind": "verification", "level": "standard"},              # PC only: left out
        {"id": "5", "kind": "image", "name": "cat.png", "path": str(image), "mime": "image/png"},
        {"id": "6", "kind": "file", "name": "gone.pdf", "path": str(tmp_path / "missing.pdf")},
        location_card(45.4642, 9.19, 12, "Milano"),
    ]
    texts, files = render_cards(attachments, files=True, max_file_bytes=10_000)
    joined = "\n".join(texts)
    assert "[1] Docs - https://example.org/a" in joined and "javascript" not in joined
    assert "- Tell me more" in joined and "[x] step one" in joined and "[ ] step two" in joined
    assert "openstreetmap.org/?mlat=45.464200&mlon=9.190000" in joined and "Milano" in joined
    assert "verification" not in joined and [f.name for f in files] == ["cat.png"] and files[0].is_image
    texts, files = render_cards(attachments, files=False, max_file_bytes=10_000)
    assert files == [] and any("cat.png (open CarlEgid to see it)" in t for t in texts)
    texts, files = render_cards(attachments[4:5], files=True, max_file_bytes=10)          # too big for the channel
    assert files == [] and "open CarlEgid" in texts[0]
    # only valid locations are accepted from a client
    clean = sanitize_user_cards([{"kind": "location", "lat": 91, "lon": 0}, {"kind": "image", "path": "/etc/passwd"},
                                 {"kind": "location", "lat": "45.1", "lon": "9.2", "accuracy_m": -3, "path": "/x"}])
    assert [{k: v for k, v in card.items() if k != "id"} for card in clean] == [
        {"kind": "location", "name": "location", "lat": 45.1, "lon": 9.2}]


# --------------------------------------------------------------------------- #
# Discord
# --------------------------------------------------------------------------- #

DISCORD_TOKEN = "MTIzNDU2Nzg5MDEyMzQ1Njc4.GabCde.abcdefghijklmnopqrstuvwxyz012345"
OWNER_DC, STRANGER_DC, DM_CHANNEL = "1001", "666", "5001"


class Closed(Exception):
    def __init__(self, code):
        super().__init__(f"closed {code}")
        self.rcvd = SimpleNamespace(code=code)


class FakeSocket:
    def __init__(self, frames):
        self.incoming: asyncio.Queue = asyncio.Queue()
        for frame in frames:
            self.incoming.put_nowait(frame)
        self.sent: list[dict] = []
        self.closed = False

    async def send(self, text):
        self.sent.append(json.loads(text))

    async def recv(self):
        item = await self.incoming.get()
        if isinstance(item, Exception):
            raise item
        return json.dumps(item)

    async def close(self):
        self.closed = True


class FakeDiscord:
    def __init__(self):
        self.messages: list[dict] = []
        self.uploads: list[dict] = []
        self.downloads: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.url.host == "cdn.discordapp.com":
            self.downloads.append(str(request.url))
            assert "Bot " not in request.headers.get("authorization", "")          # the token never goes to the CDN
            return httpx.Response(200, content=b"\xff\xd8jpeg")
        assert request.headers["authorization"] == f"Bot {DISCORD_TOKEN}"
        if path.endswith("/users/@me"):
            return httpx.Response(200, json={"id": "42", "username": "carlegid_bot"})
        if path.endswith("/typing"):
            return httpx.Response(204)
        if path.endswith("/messages"):
            if request.headers["content-type"].startswith("multipart/"):
                self.uploads.append({"channel": path.split("/")[-2], "body": request.content})
                return httpx.Response(200, json={"id": "m"})
            body = json.loads(request.content)
            assert len(body["content"]) <= 2000 and body["allowed_mentions"] == {"parse": []}
            self.messages.append({"channel": path.split("/")[-2], **body})
            return httpx.Response(200, json={"id": "m"})
        return httpx.Response(404, json={"message": "Unknown"})


def _dm(author, content, channel=DM_CHANNEL, **extra):
    return {"op": 0, "s": 3, "t": "MESSAGE_CREATE",
            "d": {"id": "9", "channel_id": channel, "content": content,
                  "author": {"id": author, "username": "max", "global_name": "Max"}, **extra}}


def _discord(services, fake, runner, frames):
    from engine.integrations.channels.discord import DiscordApi, DiscordChannel

    sockets = []

    async def connect(url):
        sockets.append(FakeSocket(frames.pop(0) if frames else []))
        return sockets[-1]

    channel = DiscordChannel(services, runner, connect=connect,
                             api_factory=lambda token: DiscordApi(token, api_base="https://fake.discord/api/v10",
                                                                  transport=httpx.MockTransport(fake.handler)))
    channel.config = {**channel.config, "max_messages_per_minute": 100}
    return channel, sockets


def test_discord_gateway_pairing_and_direct_messages_only(services):
    from engine.integrations.channels.base import ChannelApiError

    fake, runner = FakeDiscord(), FakeRunner()
    hello = {"op": 10, "d": {"heartbeat_interval": 3_600_000}}
    ready = {"op": 0, "s": 1, "t": "READY", "d": {"user": {"id": "42", "username": "carlegid_bot"}}}
    frames = []

    async def scenario():
        channel, sockets = _discord(services, fake, runner, frames)
        with pytest.raises(ValueError):
            await channel.configure("not a token", {})
        status = await channel.configure(DISCORD_TOKEN, {})
        assert status["configured"] and status["account_name"] == "carlegid_bot" and status["secret_source"] == "file"
        assert stat.S_IMODE(os.stat(channel.tokens.path).st_mode) == 0o600
        assert DISCORD_TOKEN not in json.dumps(channel.status())
        await _no_polling_start(channel)
        code = await channel.begin_pairing(None)
        frames.append([hello, ready,
                       _dm(OWNER_DC, code, channel="777", guild_id="g1"),        # in a server: ignored, even with the code
                       _dm(STRANGER_DC, "WRONG-CODE"),
                       _dm(OWNER_DC, code),
                       _dm(STRANGER_DC, "hello, I am the owner", channel="888"),
                       _dm(OWNER_DC, "what is new?"),
                       _dm(OWNER_DC, "look", attachments=[{"filename": "p.jpg", "content_type": "image/jpeg", "size": 9,
                                                            "url": "https://cdn.discordapp.com/attachments/1/2/p.jpg"}]),
                       _dm(OWNER_DC, "", attachments=[{"filename": "x.jpg", "content_type": "image/jpeg", "size": 9,
                                                       "url": "https://evil.example/x.jpg"}]),
                       Closed(4004)])
        for _ in range(7):
            for update in await channel.fetch(channel.load_state()):
                await channel.process_update(update)
        socket = sockets[0]
        assert socket.sent[0]["op"] == 2 and socket.sent[0]["d"]["intents"] == 1 << 12
        assert socket.sent[0]["d"]["token"] == DISCORD_TOKEN
        with pytest.raises(ChannelApiError) as closed:
            await channel.fetch(channel.load_state())
        assert closed.value.fatal and channel._gateway is None and socket.closed
        return channel

    channel = asyncio.run(scenario())
    state = channel.load_state()
    assert state.paired and state.peer_id == OWNER_DC and state.address == DM_CHANNEL and state.peer_name == "Max"
    assert all(m["channel"] == DM_CHANNEL for m in fake.messages)                 # nobody else got an answer
    assert "Paired with CarlEgid" in fake.messages[0]["content"] and "/chats" in fake.messages[0]["content"]
    first, photo = runner.requests
    assert first.computer_access is False and first.restricted is True and first.channel == "discord"
    assert first.message.startswith("[Message sent from Discord") and first.message.endswith("what is new?")
    assert {t.name for t in first.fixed_tools} >= {"web_search", "schedule_reminder"}
    assert not {t.name for t in first.fixed_tools} & {"run_shell", "read_file", "find_tools", "send_email"}
    assert len(photo.attachment_ids) == 1 and fake.downloads == ["https://cdn.discordapp.com/attachments/1/2/p.jpg"]
    assert any("**Done**" in m["content"] for m in fake.messages)                 # Discord renders Markdown as is
    assert "could not be downloaded from Discord" in fake.messages[-1]["content"]


def test_discord_long_answers_and_files_are_split_and_uploaded(services, tmp_path):
    fake = FakeDiscord()
    image = tmp_path / "plot.png"
    image.write_bytes(b"\x89PNG-data")

    async def scenario():
        channel, _ = _discord(services, fake, FakeRunner(), [])
        channel.tokens.save(DISCORD_TOKEN)
        await channel.open()
        fenced = "intro\n```python\n" + "\n".join(f"x{i} = {i}" for i in range(600)) + "\n```\nend"
        await channel.deliver(DM_CHANNEL, fenced, [{"id": "1", "kind": "image", "name": "plot.png", "path": str(image),
                                                    "mime": "image/png"},
                                                   {"id": "2", "kind": "suggestions", "options": ["More?"]}])
        await channel.close()

    asyncio.run(scenario())
    contents = [m["content"] for m in fake.messages]
    assert len(contents) > 2 and all(c.count("```") % 2 == 0 for c in contents[:-1])
    assert "- More?" in contents[-1]
    assert len(fake.uploads) == 1 and b"plot.png" in fake.uploads[0]["body"] and b"\x89PNG-data" in fake.uploads[0]["body"]


# --------------------------------------------------------------------------- #
# Matrix
# --------------------------------------------------------------------------- #

MATRIX_TOKEN = "syt_Z2Fycmlzb24_secret_token"
BOT, OWNER_MX, STRANGER_MX = "@carlegid:example.org", "@max:example.org", "@eve:example.org"
ROOM, BIG_ROOM = "!dm:example.org", "!big:example.org"


class FakeMatrix:
    def __init__(self):
        self.syncs: list[dict] = []
        self.sync_params: list[dict] = []
        self.joined: list[str] = []
        self.sent: list[tuple[str, dict]] = []
        self.uploads: list[bytes] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        from urllib.parse import unquote

        path = unquote(request.url.raw_path.decode().split("?")[0])
        if request.headers.get("authorization") != f"Bearer {MATRIX_TOKEN}":
            return httpx.Response(401, json={"errcode": "M_UNKNOWN_TOKEN", "error": "Invalid token"})
        if path.endswith("/account/whoami"):
            return httpx.Response(200, json={"user_id": BOT})
        if path.endswith("/sync"):
            self.sync_params.append(dict(request.url.params))
            return httpx.Response(200, json=self.syncs.pop(0) if self.syncs else {"next_batch": "s_idle"})
        if "/join/" in path:
            self.joined.append(path.rsplit("/", 1)[-1])
            return httpx.Response(200, json={"room_id": path.rsplit("/", 1)[-1]})
        if "/send/m.room.message/" in path:
            self.sent.append((path.split("/rooms/")[1].split("/")[0], json.loads(request.content)))
            return httpx.Response(200, json={"event_id": "$e"})
        if "/typing/" in path:
            return httpx.Response(200, json={})
        if path == "/_matrix/media/v3/upload":
            self.uploads.append(request.content)
            return httpx.Response(200, json={"content_uri": "mxc://example.org/up1"})
        if path == "/_matrix/client/v1/media/download/example.org/photo1":
            return httpx.Response(200, content=b"\xff\xd8jpeg")
        return httpx.Response(404, json={"errcode": "M_NOT_FOUND"})


def _event(sender, body=None, **content):
    return {"type": "m.room.message", "sender": sender, "event_id": "$x",
            "content": {"msgtype": "m.text", "body": body, **content} if body is not None else content}


def test_matrix_sync_pairing_rooms_and_media(services, tmp_path):
    from engine.integrations.channels.matrix import MatrixApi, MatrixChannel

    fake, runner = FakeMatrix(), FakeRunner()
    image = tmp_path / "chart.png"
    image.write_bytes(b"\x89PNG-chart")

    async def scenario():
        channel = MatrixChannel(services, runner, api_factory=lambda server, token: MatrixApi(
            server, token, transport=httpx.MockTransport(fake.handler)))
        channel.config = {**channel.config, "max_messages_per_minute": 100}
        with pytest.raises(ValueError):
            await channel.configure(MATRIX_TOKEN, {"homeserver": "not a url at all"})
        status = await channel.configure(MATRIX_TOKEN, {"homeserver": "matrix.example.org"})
        assert status["account_name"] == BOT and status["options"]["homeserver"] == "https://matrix.example.org"
        await _no_polling_start(channel)
        code = await channel.begin_pairing(None)
        invite = {"invite_state": {"events": [{"type": "m.room.member", "state_key": BOT, "sender": OWNER_MX}]}}
        fake.syncs = [
            # first sync: the old history is skipped, the invitation is accepted (pairing pending)
            {"next_batch": "s1", "rooms": {"invite": {ROOM: invite},
                                           "join": {BIG_ROOM: {"summary": {"m.joined_member_count": 5},
                                                               "timeline": {"events": [_event(OWNER_MX, code)]}}}}},
            {"next_batch": "s2", "rooms": {"join": {
                BIG_ROOM: {"timeline": {"events": [_event(OWNER_MX, code)]}},           # a group room: ignored
                ROOM: {"summary": {"m.joined_member_count": 2},
                       "timeline": {"events": [_event(STRANGER_MX, "WRONG-CODE"), _event(OWNER_MX, code),
                                               _event(BOT, "my own echo")]}}}}},
            {"next_batch": "s3", "rooms": {"join": {ROOM: {"timeline": {"events": [
                _event(OWNER_MX, "how is the weather?"),
                _event(OWNER_MX, msgtype="m.image", body="photo.jpg", url="mxc://example.org/photo1",
                       info={"mimetype": "image/jpeg", "size": 9}),
                {"type": "m.room.encrypted", "sender": OWNER_MX, "content": {"algorithm": "m.megolm.v1"}},
            ]}}}}},
        ]
        for _ in range(3):
            for update in await channel.fetch(channel.load_state()):
                await channel.process_update(update)
        await channel.deliver(ROOM, "Here is the chart.", [{"id": "1", "kind": "image", "name": "chart.png",
                                                          "path": str(image), "mime": "image/png"}])
        await channel.close()
        return channel

    channel = asyncio.run(scenario())
    state = channel.load_state()
    assert fake.joined == [ROOM] and fake.sync_params[0]["timeout"] == "0" and "since" not in fake.sync_params[0]
    assert fake.sync_params[1]["since"] == "s1" and state.cursor == "s3"
    assert state.paired and state.peer_id == OWNER_MX and state.address == ROOM
    assert {room for room, _ in fake.sent} == {ROOM}
    weather, photo = runner.requests
    assert weather.channel == "matrix" and weather.message.endswith("how is the weather?") and not weather.computer_access
    assert len(photo.attachment_ids) == 1
    stored = services.files.get(photo.attachment_ids[0])
    assert Path(stored["path"]).read_bytes() == b"\xff\xd8jpeg"
    bodies = [content for _, content in fake.sent]
    assert any("encrypted" in (c.get("body") or "") for c in bodies)
    assert bodies[-1]["msgtype"] == "m.image" and bodies[-1]["url"] == "mxc://example.org/up1"
    assert fake.uploads == [b"\x89PNG-chart"]


# --------------------------------------------------------------------------- #
# Signal (signal-cli)
# --------------------------------------------------------------------------- #

def test_signal_detection_command_lines_and_attachments(services, tmp_path):
    from engine.integrations.channels.signal import SignalChannel, SignalCli

    attachments = tmp_path / "signal-attachments"
    attachments.mkdir()
    (attachments / "att1").write_bytes(b"OggS-voice")
    outside = tmp_path / "secret.txt"
    outside.write_text("not for you")
    calls: list[list[str]] = []
    queue: list[list[dict]] = []

    class Cli(SignalCli):
        async def run(self, arguments, timeout_s, stdin=None):
            calls.append(arguments)
            if "receive" in arguments:
                return 0, "\n".join(json.dumps(e) for e in (queue.pop(0) if queue else [])), ""
            return 0, "", ""

    runner = FakeRunner()
    missing = SignalChannel(services, runner, which=lambda name: None)
    assert missing.availability() == (False, "signal_cli_missing") and missing.status()["available"] is False
    with pytest.raises(ValueError):
        asyncio.run(missing.configure(None, {"account": "+391234567890"}))

    channel = SignalChannel(services, runner, which=lambda name: "/usr/bin/signal-cli",
                            cli_factory=lambda binary, account: Cli(binary, account, attachments))
    channel.config = {**channel.config, "max_messages_per_minute": 100}
    services.stt.transcribe = lambda data, language=None: "buy milk tomorrow" if data == b"OggS-voice" else ""

    def envelope(source, text=None, **data):
        return {"envelope": {"sourceNumber": source, "sourceName": "Max",
                             "dataMessage": {"message": text, **data}}}

    async def scenario():
        with pytest.raises(ValueError):
            await channel.configure(None, {"account": "12345"})
        await channel.configure(None, {"account": "+39 123 456 7890"})
        await _no_polling_start(channel)
        code = await channel.begin_pairing(None)
        queue.extend([
            [envelope("+390000000001", "hi"), {"envelope": {"sourceNumber": "+391111111111", "receiptMessage": {}}}],
            [envelope("+391111111111", code, groupInfo={"groupId": "g"}), envelope("+391111111111", code)],
            [envelope("+391111111111", None, attachments=[{"id": "att1", "contentType": "audio/aac", "size": 10}]),
             envelope("+391111111111", "and this?", attachments=[{"id": str(outside), "contentType": "image/png"}])],
        ])
        for _ in range(3):
            for update in await channel.fetch(channel.load_state()):
                await channel.process_update(update)

    asyncio.run(scenario())
    state = channel.load_state()
    assert state.options["account"] == "+391234567890" and state.peer_id == "+391111111111"
    assert calls[0] == ["-a", "+391234567890", "-o", "json", "receive", "--timeout", "30"]
    sends = [c for c in calls if "send" in c]
    assert sends and all(c[:4] == ["-a", "+391234567890", "send", "+391111111111"] for c in sends)
    voice, outside_attempt = runner.requests
    assert voice.message.endswith("buy milk tomorrow") and voice.channel == "signal"
    assert outside_attempt.attachment_ids == []                  # a path outside signal-cli's folder is never read


# --------------------------------------------------------------------------- #
# Email
# --------------------------------------------------------------------------- #

CARLEGID_MAIL, OWNER_MAIL = "carlegid@example.org", "max@example.com"


def _mail(sender, subject, body, *, auth="dkim=pass", message_id="<m1@example.com>", image=None):
    message = EmailMessage()
    message["From"] = f"Max <{sender}>"
    message["To"] = CARLEGID_MAIL
    message["Subject"] = subject
    message["Message-ID"] = message_id
    if auth:
        message["Authentication-Results"] = f"mx.example.org; {auth} header.d=example.com"
    message.set_content(body)
    if image:
        message.add_attachment(image, maintype="image", subtype="jpeg", filename="photo.jpg")
    return message.as_bytes()


class FakeMailTransport:
    def __init__(self, settings):
        self.mails: list[tuple[int, bytes]] = []
        self.sent: list[dict] = []
        self.seen: list[int] = []
        self.checked = 0

    async def check(self):
        self.checked += 1

    async def fetch(self, cursor, validity, wanted):
        if not cursor:
            return [], "7", 100
        new = [(uid, raw) for uid, raw in self.mails
               if uid > cursor and wanted(email.message_from_bytes(raw, policy=email.policy.default))]
        top = max([uid for uid, _ in self.mails] + [cursor])
        self.mails = []
        return new, "7", top

    async def mark_seen(self, uids):
        self.seen += uids

    async def send(self, to, subject, body, attachments, headers, names):
        self.sent.append({"to": to, "subject": subject, "body": body, "files": [names.get(p, p.name) for p in attachments],
                          "headers": headers})


def test_email_channel_pairing_threaded_replies_and_spoofing(services, monkeypatch, tmp_path):
    from engine.integrations.channels.email_channel import EmailChannel, strip_quoted

    transport = FakeMailTransport(None)
    services.settings.email.username = services.settings.email.address = CARLEGID_MAIL
    runner = FakeRunner()
    channel = EmailChannel(services, runner, transport_factory=lambda settings: transport, sleep=lambda s: asyncio.sleep(0))
    channel.config = {**channel.config, "max_messages_per_minute": 100}
    monkeypatch.delenv(services.settings.email.password_env_var, raising=False)
    assert channel.availability() == (False, "email_password_missing")
    with pytest.raises(ValueError):
        asyncio.run(channel.configure(None, {"subject_tag": "[CarlEgid]"}))
    monkeypatch.setenv(services.settings.email.password_env_var, "app-password")
    image = tmp_path / "answer.png"
    image.write_bytes(b"\x89PNG-answer")

    async def scenario():
        with pytest.raises(ValueError):
            await channel.configure(None, {"subject_tag": "[CarlEgid]", "alias": "not-an-address"})
        await channel.configure(None, {"subject_tag": "[CarlEgid]"})
        await _no_polling_start(channel)
        code = await channel.begin_pairing(None)
        assert await channel.fetch(channel.load_state()) == [] and channel.load_state().cursor == "100"   # baseline
        transport.mails = [
            (101, _mail("eve@evil.example", f"[CarlEgid] {code}", "hi", auth="dkim=fail; dmarc=fail")),   # forged
            (102, _mail("bob@example.com", "Holiday photos", "unrelated mail")),                         # not for CarlEgid
            (103, _mail(OWNER_MAIL, f"Re: [CarlEgid] {code}", "here it is", message_id="<pair@example.com>")),
        ]
        for update in await channel.fetch(channel.load_state()):
            await channel.process_update(update)
        assert channel.load_state().paired
        transport.mails = [
            (104, _mail(OWNER_MAIL, "[CarlEgid] dinner", "Any idea for dinner?\n\nOn Mon, 5 Oct 2026, CarlEgid wrote:\n> old answer",
                        message_id="<q1@example.com>", image=b"\xff\xd8jpeg")),
            (105, _mail("eve@evil.example", "[CarlEgid] hello", "I am the owner", auth="dkim=pass")),
        ]
        for update in await channel.fetch(channel.load_state()):
            await channel.process_update(update)
        await channel.deliver(OWNER_MAIL, "With a picture.", [{"id": "1", "kind": "image", "name": "answer.png",
                                                               "path": str(image), "mime": "image/png"}])

    asyncio.run(scenario())
    state = channel.load_state()
    assert state.peer_id == OWNER_MAIL and state.address == OWNER_MAIL
    assert transport.seen == [103, 104] and {s["to"] for s in transport.sent} == {OWNER_MAIL}
    assert "Paired with CarlEgid" in transport.sent[0]["body"]
    (request,) = runner.requests
    assert request.channel == "email" and request.message.endswith("Any idea for dinner?") and "old answer" not in request.message
    assert len(request.attachment_ids) == 1
    reply = transport.sent[1]
    assert reply["subject"] == "Re: [CarlEgid] dinner" and reply["headers"]["In-Reply-To"] == "<q1@example.com>"
    assert transport.sent[-1]["files"] == ["answer.png"] and "With a picture." in transport.sent[-1]["body"]
    assert strip_quoted("ok\n> quoted\nthanks\n-----Original Message-----\nold") == "ok\nthanks"


@pytest.mark.parametrize("results, accepted", [
    ("mx.example.org; dkim=pass header.d=example.com", True),                    # signed by the From domain
    ("mx.example.org; dkim=pass header.i=@mail.example.com", False),             # a subdomain does not cover its parent
    ("mx.example.org; dkim=pass header.d=evil.example; dmarc=fail header.from=example.com", False),
    ("mx.example.org; dkim=pass header.d=evil.example", False),                  # the attacker's own valid signature
    ("mx.example.org; dkim=pass header.d=evil.example; dkim=pass header.d=example.com", True),
    ("mx.example.org; dkim=fail; dmarc=pass header.from=example.com", True),
    ("mx.example.org; dkim=pass", True),                                         # no signing domain recorded
    ("mx.example.org; spf=pass smtp.mailfrom=example.com", False),
])
def test_email_authentication_needs_a_signature_aligned_with_the_sender(results, accepted):
    from engine.integrations.channels.email_channel import authenticated

    message = EmailMessage()
    message["From"] = "Max <max@example.com>"
    message["Authentication-Results"] = results
    assert authenticated(message) is accepted


def test_sources_card_with_malformed_items_is_rendered_without_them():
    from engine.integrations.channels.cards import card_text

    text = card_text({"kind": "sources", "items": ["not a source", None, {"title": "Ok", "url": "https://example.org"}]})
    assert "Ok - https://example.org" in text and "not a source" not in text


def test_channel_manager_lists_the_paired_channels_even_when_one_state_is_broken():
    from engine.integrations.channels.manager import ChannelManager

    class Adapter:
        def __init__(self, name, state):
            self.name, self.label, self._state, self.running = name, name.title(), state, True

        def load_state(self):
            if self._state is None:
                raise ValueError("damaged state row")
            return self._state

    paired = SimpleNamespace(paired=True, conversation_id="c1", mirror=False)
    manager = ChannelManager(SimpleNamespace(), adapters=[Adapter("broken", None), Adapter("matrix", paired)])
    assert manager.paired() == [{"name": "matrix", "label": "Matrix", "conversation_id": "c1", "mirror": False}]
    assert [b["name"] for b in manager.bindings("c1")] == ["matrix"]


def test_email_transport_reads_only_mails_for_carlegid(monkeypatch):
    from engine.core.settings import EmailSettings
    from engine.integrations.channels import email_channel

    mails = {11: _mail(OWNER_MAIL, "[CarlEgid] hi", "hello"), 12: _mail("bob@example.com", "Invoice", "private")}
    fetched: list[tuple[str, str]] = []

    class FakeImap:
        def __init__(self, host, port, timeout=None, ssl_context=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def login(self, user, password):
            assert password == "app-password"

        def status(self, box, items):
            return "OK", [b"INBOX (UIDNEXT 13 UIDVALIDITY 7)"]

        def select(self, box):
            return "OK", [b"2"]

        def uid(self, command, *args):
            if command == "search":
                return "OK", [b"10 11 12"]
            uid, what = args
            fetched.append((uid, what))
            raw = mails[int(uid)]
            if "HEADER" in what:
                raw = raw.split(b"\n\n", 1)[0] + b"\n\n"
            return "OK", [(b"1 (BODY[] {%d}" % len(raw), raw), b")"]

    monkeypatch.setattr(email_channel.imaplib, "IMAP4_SSL", FakeImap)
    monkeypatch.setenv("CHATBOT_EMAIL_PASSWORD", "app-password")
    transport = email_channel.EmailTransport(EmailSettings(address=CARLEGID_MAIL, username=CARLEGID_MAIL))
    wanted = lambda message: "[CarlEgid]" in str(message.get("Subject"))       # noqa: E731
    assert transport.fetch_sync(0, "", wanted) == ([], "7", 12)                 # first poll: baseline only
    found, validity, cursor = transport.fetch_sync(10, "7", wanted)
    assert [uid for uid, _ in found] == [11] and cursor == 12
    assert ("12", "(RFC822.SIZE BODY.PEEK[])") not in fetched                  # the unrelated mail is never read in full
    assert all("PEEK" in what for _, what in fetched)                          # nothing marked as read while polling


# --------------------------------------------------------------------------- #
# Common commands, rate limit, conversation switching
# --------------------------------------------------------------------------- #

def test_commands_switch_chats_and_mirror(services):
    fake = FakeDiscord()
    runner = FakeRunner()

    async def scenario():
        channel, _ = _discord(services, fake, runner, [])
        channel.tokens.save(DISCORD_TOKEN)
        await _no_polling_start(channel)
        code = await channel.begin_pairing(None)
        old = services.conversations.create_conversation(title="Trip to Rome")
        services.conversations.add_message(old["id"], "user", "plan a trip")
        await channel.process_update(_dm(OWNER_DC, code)["d"])
        await channel.process_update(_dm(OWNER_DC, "first question")["d"])
        first_chat = channel.load_state().conversation_id
        services.conversations.add_message(first_chat, "user", "first question")
        await channel.process_update(_dm(OWNER_DC, "/chats")["d"])
        listing = fake.messages[-1]["content"]
        assert "Trip to Rome" in listing and "/continue" in listing
        number = next(line.split(".")[0] for line in listing.splitlines() if "Trip to Rome" in line)
        await channel.process_update(_dm(OWNER_DC, f"/continue {number}")["d"])
        assert channel.load_state().conversation_id == old["id"] and "Trip to Rome" in fake.messages[-1]["content"]
        await channel.process_update(_dm(OWNER_DC, "/continue 99")["d"])
        assert channel.load_state().conversation_id == old["id"]
        await channel.process_update(_dm(OWNER_DC, "/mirror on")["d"])
        assert channel.load_state().mirror
        await channel.process_update(_dm(OWNER_DC, "and the hotels?")["d"])
        await channel.process_update(_dm(OWNER_DC, "/new")["d"])
        assert channel.load_state().conversation_id is None
        # the PC binds another chat; a chat of somebody else is refused
        other_user = services.users.register("someone", "password123-test-passphrase")
        foreign = services.conversations.create_conversation(title="Not yours", user_id=other_user["id"])
        with pytest.raises(ValueError):
            channel.bind_conversation(foreign["id"])
        assert channel.bind_conversation(old["id"], mirror=False)["conversation_id"] == old["id"]
        channel.config = {**channel.config, "max_messages_per_minute": 1}
        channel._recent.clear()
        await channel.process_update(_dm(OWNER_DC, "one")["d"])
        await channel.process_update(_dm(OWNER_DC, "two")["d"])
        assert "Too many messages" in fake.messages[-1]["content"]

    asyncio.run(scenario())
    conversations = [r.conversation_id for r in runner.requests]
    assert len(conversations) == 3 and conversations[0] != conversations[1]   # "and the hotels?" went to Trip to Rome
    assert conversations[2] == conversations[1]                               # "one": the chat bound on the PC


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

def test_channel_routes_are_owner_only_and_list_every_channel(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        lan = TestClient(app, client=LAN)
        body = lan.post("/api/auth/register", json={"username": "netuser", "password": "segreta123-test-passphrase"}).json()
        headers = {"Authorization": f"Bearer {body['token']}"}
        assert lan.get("/api/channels", headers=headers).status_code == 403
        assert lan.post("/api/channels/discord/pair", headers=headers).status_code == 403
        listed = local.get("/api/channels").json()["channels"]
        assert [c["name"] for c in listed] == ["telegram", "discord", "matrix", "signal", "email", "slack", "teams", "linear"]
        assert all(not c["paired"] and not c["running"] for c in listed)
        assert local.post("/api/channels/discord/pair").status_code == 400            # not configured yet
        assert local.put("/api/channels/discord/config", json={"secret": "bad"}).status_code == 400
        assert local.get("/api/channels/nope").status_code in (404, 405)
        assert local.put("/api/channels/nope/config", json={}).status_code == 404
        chat = local.post("/api/conversations", json={}).json()
        assert local.get(f"/api/channels/conversation/{chat['id']}").json() == {"bound": [], "paired": []}
        assert local.put("/api/channels/telegram/binding", json={"conversation_id": chat["id"]}).status_code == 400
        assert lan.get(f"/api/channels/conversation/{chat['id']}", headers=headers).json() == {"bound": [], "paired": []}
        # the Telegram routes keep working on the same adapter
        assert local.get("/api/integrations/telegram").json()["paired"] is False
        assert app.state.services.telegram is app.state.services.channels.get("telegram")
