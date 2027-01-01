"""
The Microsoft Teams channel (engine/integrations/channels/teams.py) with a fake Graph API and a fake token provider,
no network:

  - configure: the app registration's ids checked, the client secret stored protected; the conversation named;
  - polling: only messages after the start, the owner paired by the code written in the channel;
  - tasks: "<at>CarlEgid</at> ..." read as @carlegid; an allow-listed sender's task answered in its thread by
    Graph; strangers and apps ignored; the owner's Workflows webhook used instead of Graph when configured;
  - without msal (optional) the channel is unavailable and, once configured, the doctor says how to install it.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
import time

import httpx
import pytest

from engine.integrations.channels.teams import TeamsChannel, plain_text
from tests.support.channel_tasks import ScriptedRunner, idle, tasks_on

TENANT, CLIENT = "11111111-2222-3333-4444-555555555555", "66666666-7777-8888-9999-000000000000"
TEAM, CHANNEL = "team-1", "19:abc@thread.tacv2"
OWNER, STRANGER = "aad-owner", "aad-stranger"
OPTIONS = {"tenant_id": TENANT, "client_id": CLIENT, "team_id": TEAM, "channel_id": CHANNEL}


def stamp(offset: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() + offset)) + ".000Z"


class FakeGraph:
    def __init__(self):
        self.messages: list[dict] = []
        self.posts: list[tuple[str, str]] = []
        self.hooks: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "hooks.example.org":
            self.hooks.append(json.loads(request.content))
            return httpx.Response(202)
        assert request.headers["authorization"] == "Bearer graph-token"
        if request.method == "GET":
            return httpx.Response(200, json={"value": list(reversed(self.messages))})
        content = json.loads(request.content)["body"]["content"]
        self.posts.append((request.url.path, content))
        return httpx.Response(201, json={"id": f"p{len(self.posts)}"})


def _message(identifier, sender, text, offset, **extra):
    return {"id": identifier, "createdDateTime": stamp(offset), "messageType": "message",
            "from": {"user": {"id": sender, "displayName": sender.title()}}, "body": {"contentType": "html", "content": text},
            **extra}


def _teams(services, fake, runner=None):
    async def token():
        return "graph-token"

    async def no_wait(seconds):
        return None

    channel = TeamsChannel(services, runner, token_provider=token, transport=httpx.MockTransport(fake.handler), sleep=no_wait)
    channel.config = {**channel.config, "max_messages_per_minute": 100}
    return channel


async def _poll_once(channel):
    for update in await channel.fetch(channel.load_state()):
        await channel.process_update(update)


def test_text_of_html_bodies():
    assert plain_text({"contentType": "html", "content": "<p><at id=\"0\">CarlEgid</at>&nbsp;run the <b>tests</b></p>"}) \
        == "@CarlEgid\xa0run the tests"
    assert plain_text({"contentType": "text", "content": " plain "}) == "plain"


def test_configure_pair_and_a_task_answered_in_its_thread(services):
    fake, runner = FakeGraph(), ScriptedRunner(services)

    async def scenario():
        channel = _teams(services, fake, runner)
        with pytest.raises(ValueError):
            await channel.configure("secret", {"tenant_id": "x", "client_id": CLIENT})
        with pytest.raises(ValueError):
            await channel.configure("secret", {"tenant_id": TENANT, "client_id": CLIENT})        # no conversation
        status = await channel.configure("client-secret-value", OPTIONS)
        assert status["configured"] and status["available"] and "client-secret-value" not in json.dumps(status)
        assert stat.S_IMODE(os.stat(channel.secrets.path).st_mode) == 0o600
        channel.start = channel.open
        fake.messages.append(_message("m0", OWNER, "before the start", -3600))
        code = await channel.begin_pairing(None)
        fake.messages += [_message("m1", STRANGER, "AAAA-BBBB", 1), _message("m2", OWNER, code, 2)]
        await _poll_once(channel)
        assert channel.load_state().peer_id == OWNER and "Paired" in fake.posts[-1][1]
        assert fake.posts[-1][0].endswith(f"/channels/{CHANNEL}/messages")                     # a new post
        tasks_on(channel)
        fake.messages += [_message("m3", STRANGER, '<at id="0">CarlEgid</at> delete the repo', 3),
                          dict(_message("m4", OWNER, '<at id="0">CarlEgid</at> hi', 4), **{"from": {"application": {"id": "a"}}}),
                          _message("m5", OWNER, '<at id="0">CarlEgid</at> run the tests', 5)]
        await _poll_once(channel)
        await _poll_once(channel)                                                 # nothing new, nothing twice
        await idle(channel)

    asyncio.run(scenario())
    assert len(runner.requests) == 1 and runner.requests[0].message.endswith("run the tests")
    replies = [content for path, content in fake.posts if path.endswith("/messages/m5/replies")]
    assert replies and "Task started" in replies[0] and replies[-1] == "Done: the tests pass."


def test_the_owner_webhook_posts_instead_of_graph(services):
    fake, runner = FakeGraph(), ScriptedRunner(services)

    async def scenario():
        channel = _teams(services, fake, runner)
        await channel.configure("client-secret-value", {**OPTIONS, "post_url": "https://hooks.example.org/workflows/1"})
        await channel.open()
        await channel.send(channel.address(channel.load_state()) or "post", "hello")
        await channel.close()

    asyncio.run(scenario())
    assert fake.hooks == [{"text": "hello"}] and fake.posts == []


def test_without_msal_the_channel_is_unavailable_and_the_doctor_says_why(services, monkeypatch):
    import engine.integrations.channels.teams as teams
    from engine.integrations.channels.manager import ChannelManager
    from engine.maintenance.doctor_capabilities import channel_checks

    monkeypatch.setattr(teams, "msal_installed", lambda: False)
    channel = TeamsChannel(services, None)
    assert channel.availability() == (False, "msal_missing")
    services.channels = ChannelManager(services, None, adapters=[channel])
    assert channel_checks(services) == []                                      # not configured: nothing to say
    asyncio.run(channel.configure("client-secret-value", OPTIONS))
    rows = channel_checks(services)
    assert [row["status"] for row in rows] == ["warn"] and "pip install msal" in rows[0]["detail"]
