"""
The `connectors` capability of an artifact (engine/assistant/artifacts/runtime/connectors.py) through the real engine,
under the response-contract guard, with the artifacts core of tests/support/fakes/artifact_core.py and a Todoist
connector tool whose call is recorded instead of going online:
  - undeclared capability, undeclared connector, not allowed by the owner (and "no" kept) -> 403;
  - a write operation -> 403 even with the connector's writes on; an unknown one 400; bad arguments 400;
  - another user's private artifact -> 404; a viewer of a shared one only with the owner's "shared" grant;
  - only the owner decides; the answer is marked untrusted and cut beyond the size cap; the rate limit -> 429.
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

from fastapi.testclient import TestClient

from engine.assistant.artifacts.runtime import connectors as connecting
from engine.integrations.connectors import catalog
from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.tool import ConnectorTool
from tests.support.fakes.artifact_core import FakeArtifactCore

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
BASE = "/api/artifacts/{}/runtime"


class RecordedTodoist(ConnectorTool):
    """The Todoist connector with its writes on, answering from memory."""

    def __init__(self, folder: Path, answer=None):
        super().__init__(catalog.get("todoist"), ServiceConfig(name="todoist", enabled=True, writes=True),
                         Credential(ServiceConfig(name="todoist"), folder))
        self.calls: list = []
        self.answer = answer if answer is not None else [{"id": "1", "content": "Buy milk"}]

    async def call(self, operation, args, profile=""):
        self.calls.append((operation.name, dict(args)))
        return self.answer


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


@contextmanager
def _engine(tmp_path, answer=None):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        services = app.state.services
        core = FakeArtifactCore()
        services.artifacts = core
        tool = RecordedTodoist(tmp_path, answer)
        services.tools.register(tool)
        alice = services.users.register("alice", "correct-horse-1", "Alice")
        bob = services.users.register("bob", "correct-horse-2", "Bob")
        as_alice = {"Authorization": f"Bearer {services.users.create_session(alice['id'])}"}
        network = TestClient(app, client=LAN)
        network.headers["Authorization"] = f"Bearer {services.users.create_session(bob['id'])}"
        connecting.LIMITER = connecting.AskLimiter(connecting.CALLS_PER_MINUTE, connecting.CALLS_PER_HOUR)
        try:
            yield local, network, as_alice, core, tool, alice
        finally:
            services.tools.unregister(tool.name)


def _call(client, artifact, operation="tasks", args=None, headers=None, connector="todoist"):
    return client.post(f"{BASE.format(artifact)}/connectors/call", headers=headers or {},
                       json={"connector": connector, "operation": operation, "args": args or {}})


def test_declared_allowed_reads_only(isolated_settings, tmp_path):
    with _engine(tmp_path) as (local, network, as_alice, core, tool, alice):
        core.add("plain", alice["id"], {"db": True})
        core.add("art1", alice["id"], {"connectors": ["todoist"]})
        assert _call(local, "plain", headers=as_alice).status_code == 403                     # undeclared capability
        assert _call(local, "art1", headers=as_alice, connector="github").status_code == 403   # undeclared connector
        assert _call(local, "art1", headers=as_alice).status_code == 403                      # the owner did not allow
        grants = _ok(local.get(f"{BASE.format('art1')}/connectors", headers=as_alice))["connectors"]
        assert grants[0]["name"] == "todoist" and grants[0]["available"] is True and grants[0]["allowed"] == "unset"
        assert "tasks" in grants[0]["operations"] and "task_create" not in grants[0]["operations"]
        decided = _ok(local.put(f"{BASE.format('art1')}/permissions/connectors/todoist", headers=as_alice,
                                json={"allowed": True}))
        assert decided == {"capability": "connector:todoist", "state": "allowed", "shared": "unset"}
        answer = _ok(_call(local, "art1", args={"limit": 5}, headers=as_alice))
        assert answer == {"connector": "todoist", "operation": "tasks", "untrusted": True, "truncated": False,
                          "data": [{"id": "1", "content": "Buy milk"}]}
        assert tool.calls == [("tasks", {"limit": 5})]
        # a write is refused whatever the connector's writes say; unknown operations and bad arguments too
        assert _call(local, "art1", "task_create", {"content": "x"}, headers=as_alice).status_code == 403
        assert _call(local, "art1", "shell", headers=as_alice).status_code == 400
        assert _call(local, "art1", "filter", {"nope": 1}, headers=as_alice).status_code == 400
        assert len(tool.calls) == 1
        _ok(local.put(f"{BASE.format('art1')}/permissions/connectors/todoist", headers=as_alice, json={"allowed": False}))
        assert _call(local, "art1", headers=as_alice).status_code == 403                      # "no" is kept


def test_other_users_private_404_and_shared_viewers_need_the_owners_grant(isolated_settings, tmp_path):
    with _engine(tmp_path) as (local, network, as_alice, core, tool, alice):
        core.add("art1", alice["id"], {"connectors": ["todoist"]})
        _ok(local.put(f"{BASE.format('art1')}/permissions/connectors/todoist", headers=as_alice, json={"allowed": True}))
        assert _call(network, "art1").status_code == 404                                      # bob: private, not his
        core.add("art2", alice["id"], {"connectors": ["todoist"]}, visibility="shared", share_token="tok-123")
        share = {"X-CarlEgid-Share": "tok-123"}
        _ok(local.put(f"{BASE.format('art2')}/permissions/connectors/todoist", headers=as_alice, json={"allowed": True}))
        assert _call(network, "art2", headers=share).status_code == 403                       # owner only by default
        assert network.put(f"{BASE.format('art2')}/permissions/connectors/todoist", headers=share,
                           json={"allowed": True, "shared": True}).status_code == 403        # only the owner decides
        _ok(local.put(f"{BASE.format('art2')}/permissions/connectors/todoist", headers=as_alice,
                      json={"allowed": True, "shared": True}))
        assert _ok(_call(network, "art2", headers=share))["untrusted"] is True


def test_the_answer_is_capped_and_the_calls_are_limited(isolated_settings, tmp_path):
    big = [{"text": "x" * 1000} for _ in range(400)]
    with _engine(tmp_path, answer=big) as (local, network, as_alice, core, tool, alice):
        core.add("art1", alice["id"], {"connectors": {"names": ["todoist"]}})
        _ok(local.put(f"{BASE.format('art1')}/permissions/connectors/todoist", headers=as_alice, json={"allowed": True}))
        answer = _ok(_call(local, "art1", headers=as_alice))
        assert answer["truncated"] is True and len(answer["data"]) == connecting.MAX_RESULT_CHARS
        connecting.LIMITER = connecting.AskLimiter(1, 10)
        assert _call(local, "art1", headers=as_alice).status_code == 200
        assert _call(local, "art1", headers=as_alice).status_code == 429


def test_declared_connectors_reads_every_form():
    assert connecting.declared_connectors({"capabilities": {"connectors": ["Todoist", "github", "todoist"]}}) == \
        ["todoist", "github"]
    assert connecting.declared_connectors({"capabilities": {"connectors": {"names": ["gitlab"]}}}) == ["gitlab"]
    assert connecting.declared_connectors({"capabilities": {"connectors": {"notion": True, "jira": False}}}) == ["notion"]
    assert connecting.declared_connectors({"capabilities": {"connectors": "x y"}}) == []
    assert connecting.declared_connectors({"capabilities": {}}) == []
