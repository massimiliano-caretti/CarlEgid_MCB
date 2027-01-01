"""
The Linear channel (engine/integrations/channels/linear.py) with a fake GraphQL API, no network:

  - configure: the API key checked with the viewer query and stored protected;
  - pairing: "@carlegid <code>" in a comment by the owner; assignments are never read as a pairing code;
  - an issue assigned to CarlEgid's user BY the owner starts a task in the repository's chat (the issue's text and
    Linear's suggested branch), a stranger's assignment is ignored, each assignment runs once;
  - progress as one edited comment, the report as a comment, the branch and the pull-request form link when the
    task changed code (the pull request itself stays the owner's click);
  - a permission request waits in CarlEgid (Linear is no place to approve) and the PC's decision ends the wait;
  - an authentication error stops the polling.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import stat
import subprocess
import time

import httpx
import pytest

from engine.integrations.channels.linear import LinearApi, LinearChannel
from tests.support.channel_tasks import ScriptedRunner, idle, tasks_on, until

KEY = "lin_api_" + "a1B2c3D4e5" * 4
VIEWER, OWNER, STRANGER = "user-carlegid", "user-max", "user-eve"
ISSUE = {"id": "issue-1", "identifier": "ENG-42", "title": "Login fails on Safari", "description": "Steps: open /login",
         "url": "https://linear.app/acme/issue/ENG-42", "branchName": "max/eng-42-login-fails"}


def stamp(offset: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() + offset)) + ".000Z"


class FakeLinear:
    def __init__(self):
        self.comments: list[dict] = []
        self.issues: list[dict] = []
        self.created: list[dict] = []
        self.updated: list[dict] = []
        self.auth_error = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == KEY
        body = json.loads(request.content)
        query, variables = body["query"], body["variables"]
        if self.auth_error:
            return httpx.Response(400, json={"errors": [{"message": "Authentication required",
                                                         "extensions": {"code": "AUTHENTICATION_ERROR"}}]})
        if "viewer {" in query:
            return httpx.Response(200, json={"data": {"viewer": {"id": VIEWER, "name": "CarlEgid", "displayName": "carlegid"}}})
        if "commentCreate" in query:
            self.created.append(variables)
            return httpx.Response(200, json={"data": {"commentCreate": {"success": True, "comment": {"id": f"c{len(self.created)}"}}}})
        if "commentUpdate" in query:
            self.updated.append(variables)
            return httpx.Response(200, json={"data": {"commentUpdate": {"success": True}}})
        if "comments(" in query:
            found = [c for c in self.comments if c["createdAt"] > variables["since"]
                     and variables["word"].lower() in c["body"].lower()]
            return httpx.Response(200, json={"data": {"comments": {"nodes": found}}})
        if "issues(" in query:
            return httpx.Response(200, json={"data": {"issues": {"nodes": self.issues}}})
        return httpx.Response(400, json={"errors": [{"message": "unknown query"}]})


def _linear(services, fake, runner=None):
    async def no_wait(seconds):
        return None

    channel = LinearChannel(services, runner, sleep=no_wait,
                            api_factory=lambda key: LinearApi(key, url="https://fake.linear/graphql",
                                                              transport=httpx.MockTransport(fake.handler)))
    channel.config = {**channel.config, "max_messages_per_minute": 100}
    return channel


def _assigned(by, offset, change_id):
    history = {"nodes": [{"id": change_id, "createdAt": stamp(offset), "actor": {"id": by, "name": by},
                          "toAssignee": {"id": VIEWER}}]}
    return {**ISSUE, "history": history}


async def _poll_once(channel):
    for update in await channel.fetch(channel.load_state()):
        await channel.process_update(update)


def _repository(folder):
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.org", "HOME": str(folder), "PATH": "/usr/bin:/bin"}
    for args in (["init", "-q", "-b", "main"], ["commit", "-q", "--allow-empty", "-m", "first"],
                 ["remote", "add", "origin", "https://github.com/acme/web.git"],
                 ["checkout", "-q", "-b", "max/eng-42-login-fails"], ["commit", "-q", "--allow-empty", "-m", "fix"]):
        subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, env=env)


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_pairing_assignment_task_progress_report_and_pull_request_link(services, tmp_path):
    _repository(tmp_path)
    fake = FakeLinear()
    runner = ScriptedRunner(services, events=[{"type": "tool_call", "name": "read_file", "arguments": {"path": "login.ts"}}])

    async def scenario():
        channel = _linear(services, fake, runner)
        with pytest.raises(ValueError):
            await channel.configure("not-a-key", {})
        status = await channel.configure(KEY, {})
        assert status["account_name"] == "carlegid" and KEY not in json.dumps(status)
        assert stat.S_IMODE(os.stat(channel.tokens.path).st_mode) == 0o600
        channel.start = channel.open
        code = await channel.begin_pairing(None)
        fake.issues = [_assigned(OWNER, 1, "h0")]                     # not paired yet: never read as a code
        fake.comments.append({"id": "k1", "body": f"@carlegid {code}", "createdAt": stamp(2),
                              "user": {"id": OWNER, "name": "Max"}, "issue": ISSUE})
        await _poll_once(channel)
        assert channel.load_state().peer_id == OWNER and "Paired" in fake.created[-1]["body"]
        assert runner.requests == []
        tasks_on(channel, folder=str(tmp_path), dedicated=["*"])
        fake.issues = [_assigned(STRANGER, 3, "h1"), _assigned(OWNER, 4, "h2")]
        await _poll_once(channel)
        await idle(channel)
        await _poll_once(channel)                                      # the same assignment: not again
        await idle(channel)

    asyncio.run(scenario())
    assert len(runner.requests) == 1
    request = runner.requests[0]
    assert "ENG-42 Login fails on Safari" in request.message and "Suggested branch: max/eng-42-login-fails" in request.message
    bodies = [c["body"] for c in fake.created if c["issue"] == "issue-1"]
    assert any("Task started" in body for body in bodies) and any("🔧 read_file: login.ts" in body for body in bodies)
    assert fake.updated and fake.updated[-1]["body"].startswith("✅ Done")
    assert "Done: the tests pass." in bodies
    assert "https://github.com/acme/web/compare/main...max/eng-42-login-fails?expand=1" in bodies[-1]


def test_a_permission_waits_in_carlegid_and_the_pc_decides(services):
    fake = FakeLinear()
    ask = {"type": "permission_request", "request_id": "r1", "tool": "edit_file", "summary": "Edit login.ts",
           "arguments": {}}
    runner = ScriptedRunner(services, events=[ask], wait=True)

    async def scenario():
        channel = _linear(services, fake, runner)
        await channel.configure(KEY, {})
        await channel.open()
        state = channel.load_state()
        state.enabled, state.peer_id, state.address = True, OWNER, "issue-1"
        channel.save_state(state)
        tasks_on(channel, dedicated=["*"])
        fake.issues = [_assigned(OWNER, 1, "h9")]
        await _poll_once(channel)
        relay = channel.approval_relay()
        await until(relay.waiting)
        assert relay.waiting()[0].approver is None                   # nobody asked on Linear itself
        assert any("Waiting for the owner's approval: Edit login.ts" in c["body"] for c in fake.created)
        runner._resolve("r1", "allow_once")                          # the owner answered the PC dialog
        await idle(channel)
        assert relay.waiting() == []
        await channel.close()

    asyncio.run(scenario())
    assert runner.decisions == [("r1", "allow_once")]


def test_an_authentication_error_stops_the_polling(services):
    from engine.integrations.channels.common import ChannelApiError

    fake = FakeLinear()

    async def scenario():
        channel = _linear(services, fake)
        await channel.configure(KEY, {})
        await channel.open()
        fake.auth_error = True
        with pytest.raises(ChannelApiError) as raised:
            await channel.fetch(channel.load_state())
        await channel.close()
        return raised.value

    error = asyncio.run(scenario())
    assert error.fatal and error.status_code == 401
