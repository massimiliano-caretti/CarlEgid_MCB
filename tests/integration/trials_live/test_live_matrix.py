"""
The Matrix channel (engine/integrations/channels/matrix.py) against a real homeserver: a Conduit stand-in on
127.0.0.1 (scripts/trials/trial_matrix.py), the same steps as the unit test's fake (tests/unit/integrations/channels/
test_channels.py), with real HTTP, real /sync batches, real media and the real pairing:

  - the access token is checked (whoami) and a wrong one refused;
  - while pairing, the owner's direct-room invitation is joined; the first sync skips the old history; the code typed
    in a room with three members is ignored (not a direct chat); the code in the direct room pairs the owner;
  - the owner's text and picture reach a chat turn (the picture stored as an attachment, its bytes downloaded);
    an encrypted event is answered with the explanation; the answer and a picture card come back in the room.

The chat turn is a fake runner (no model): this checks the channel, not the model.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from pathlib import Path

import httpx
import pytest

PASSWORD = "trial-" + secrets.token_hex(8)


class FakeRunner:
    def __init__(self):
        self.requests = []

    def validate(self, request):
        pass

    async def stream_turn(self, request):
        self.requests.append(request)
        for event in ({"type": "message_start"}, {"type": "token", "text": "**Done**: sunny."}):
            yield f"data: {json.dumps(event)}\n\n"
        yield 'data: {"type": "done"}\n\n'


class Homeserver:
    """The client-server calls of the people in the trial (the owner, a stranger), with plain httpx."""

    def __init__(self, base: str):
        self.base = base
        self.http = httpx.Client(base_url=base, timeout=30)

    def register(self, name: str) -> tuple[str, str]:
        body = {"username": name, "password": PASSWORD, "inhibit_login": False}
        first = self.http.post("/_matrix/client/v3/register", json=body)
        if first.status_code == 401:
            body["auth"] = {"type": "m.login.dummy", "session": first.json()["session"]}
            first = self.http.post("/_matrix/client/v3/register", json=body)
        assert first.status_code == 200, first.text
        return first.json()["user_id"], first.json()["access_token"]

    def call(self, token: str, method: str, path: str, headers: dict | None = None, **kwargs) -> dict:
        answer = self.http.request(method, path, headers={"Authorization": f"Bearer {token}", **(headers or {})},
                                   **kwargs)
        assert answer.status_code == 200, (path, answer.text)
        return answer.json() if answer.content else {}

    def room(self, token: str, invite: list[str], direct: bool) -> str:
        return self.call(token, "POST", "/_matrix/client/v3/createRoom",
                         json={"invite": invite, "is_direct": direct, "preset": "private_chat"})["room_id"]

    def send(self, token: str, room: str, content: dict, kind: str = "m.room.message") -> None:
        self.call(token, "PUT", f"/_matrix/client/v3/rooms/{room}/send/{kind}/{secrets.token_hex(6)}", json=content)

    def text(self, token: str, room: str, body: str) -> None:
        self.send(token, room, {"msgtype": "m.text", "body": body})

    def upload(self, token: str, data: bytes, name: str, mime: str) -> str:
        return self.call(token, "POST", f"/_matrix/media/v3/upload?filename={name}", content=data,
                         headers={"Content-Type": mime})["content_uri"]

    def messages(self, token: str, room: str) -> list[dict]:
        found = self.call(token, "GET", f"/_matrix/client/v3/rooms/{room}/messages",
                          params={"dir": "b", "limit": 50})
        return found.get("chunk") or []


def _until(check, seconds: float = 20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = check()
        if found:
            return found
        time.sleep(0.3)
    return check()


def test_matrix_channel_against_a_real_homeserver(standin, services, tmp_path):
    from engine.integrations.channels.matrix import MatrixChannel

    server = Homeserver(f"http://127.0.0.1:{standin['port']}")
    bot, bot_token = server.register("carlegid" + secrets.token_hex(3))
    owner, owner_token = server.register("owner" + secrets.token_hex(3))
    stranger, stranger_token = server.register("stranger" + secrets.token_hex(3))
    runner = FakeRunner()
    picture = tmp_path / "chart.png"
    picture.write_bytes(b"\x89PNG-trial-chart")

    async def scenario():
        channel = MatrixChannel(services, runner)
        channel.config = {**channel.config, "max_messages_per_minute": 100, "sync_timeout_ms": 1000}
        with pytest.raises(ValueError):
            await channel.configure("syt_not_a_real_token_" + secrets.token_hex(8), {"homeserver": server.base})
        status = await channel.configure(bot_token, {"homeserver": server.base})
        assert status["account_name"] == bot

        async def start():
            await channel.open()
        channel.start = start                         # no background polling: the test drives each /sync
        await channel.start()
        old_room = server.room(owner_token, [], direct=False)
        server.text(owner_token, old_room, "old history before CarlEgid listened")
        code = await channel.begin_pairing(None)
        direct = server.room(owner_token, [bot], direct=True)
        group = server.room(owner_token, [bot, stranger], direct=False)

        async def drain(rounds: int = 1):
            for _ in range(rounds):
                for update in await channel.fetch(channel.load_state()):
                    await channel.process_update(update)

        await drain()                                 # the first sync: invitations joined, history skipped
        await asyncio.to_thread(server.call, stranger_token, "POST", f"/_matrix/client/v3/join/{group}", json={})
        await drain()
        server.text(owner_token, group, code)        # three members: not a direct chat, ignored
        await drain()
        assert not channel.load_state().paired
        server.text(owner_token, direct, code)
        await drain(2)
        state = channel.load_state()
        assert state.paired and state.peer_id == owner and state.address == direct
        server.text(owner_token, direct, "how is the weather?")
        uri = server.upload(owner_token, b"\xff\xd8trial-jpeg", "photo.jpg", "image/jpeg")
        server.send(owner_token, direct, {"msgtype": "m.image", "body": "photo.jpg", "url": uri,
                                          "info": {"mimetype": "image/jpeg", "size": 13}})
        server.send(owner_token, direct, {"algorithm": "m.megolm.v1.aes-sha2", "ciphertext": "x"}, "m.room.encrypted")
        await drain(3)
        await channel.deliver(direct, "Here is the chart.", [{"id": "1", "kind": "image", "name": "chart.png",
                                                            "path": str(picture), "mime": "image/png"}])
        await channel.close()
        return channel, direct

    channel, direct = asyncio.run(scenario())
    texts = [request.message for request in runner.requests]
    assert any(text.endswith("how is the weather?") for text in texts), texts
    assert all(request.channel == "matrix" and not request.computer_access for request in runner.requests)
    photo = next(request for request in runner.requests if request.attachment_ids)
    stored = services.files.get(photo.attachment_ids[0])
    assert Path(stored["path"]).read_bytes() == b"\xff\xd8trial-jpeg"
    assert not any("old history" in text for text in texts)

    def from_bot():
        return [event["content"] for event in server.messages(owner_token, direct) if event.get("sender") == bot]
    sent = _until(lambda: (found := from_bot()) and any(c.get("msgtype") == "m.image" for c in found) and found)
    bodies = " ".join(str(content.get("body") or "") for content in sent)
    assert "encrypted" in bodies and "Here is the chart." in bodies and "sunny" in bodies, bodies
    image = next(content for content in sent if content.get("msgtype") == "m.image")
    assert image["url"].startswith("mxc://") and image["body"] == "chart.png"
