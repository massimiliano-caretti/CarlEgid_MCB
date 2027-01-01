"""
GET /api/agent-sessions (engine/api/routes/chat/agent_sessions.py, the agents board PC-3.5): the caller's own running
sessions only (a network user never sees the owner's, the owner never another user's: the board can only stop and
approve through the chat's own routes, which check the same ownership); the `carlegid batch` counts only for the
owner; nothing running costs no diff count.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from engine.agents.runs import agent_runs
from engine.agents.runs.turn_broadcast import TurnBroadcast
from engine.core import stream_events


class Runner:
    """The live turns of the ChatRunner the board reads (the real one is replaced for the request only)."""

    def __init__(self, users, broadcasts):
        self.users, self.broadcasts = users, broadcasts

    def active_conversations(self, user_id=None, all_users=True):
        return [cid for cid, uid in self.users.items() if all_users or uid == user_id]

    def turn_broadcast(self, conversation_id):
        return self.broadcasts.get(conversation_id)

    def chat_state(self, conversation_id):
        return "running"


@pytest.fixture()
def clients(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        mario = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()
        yield app, local, TestClient(app, client=("192.168.1.50", 50000)), \
            {"Authorization": f"Bearer {mario['token']}"}, mario["user"]["id"]
    agent_runs.install(None)


def test_each_person_sees_only_his_own_sessions_and_the_owner_the_batches(clients):
    app, local, network, mario, mario_id = clients
    services = app.state.services
    owners = services.conversations.create_conversation(title="Owner's work", model="qwen-test")
    his = services.conversations.create_conversation(title="Mario's work", user_id=mario_id)
    broadcast = TurnBroadcast(owners["id"], None)
    agent_runs.install(None)

    async def ask():                       # an undecided request the manager waits on (as request() leaves it)
        request = stream_events.permission_request("p1", "run_shell", {"command": "pytest"}, "Run the tests")
        await broadcast.emit(request)
    asyncio.run(ask())
    services.permissions.conversation_of = lambda request_id: owners["id"] if request_id == "p1" else None
    real = app.state.chat_runner
    app.state.chat_runner = Runner({owners["id"]: None, his["id"]: mario_id}, {owners["id"]: broadcast})
    try:
        from engine.coding.batch.registry import registry_of

        registry_of(services).report("b1", {"title": "Fix issues", "items": [{"n": 1, "state": "queued"}]})
        mine = local.get("/api/agent-sessions").json()
        theirs = network.get("/api/agent-sessions", headers=mario).json()
    finally:
        app.state.chat_runner = real
    assert [row["title"] for row in mine["sessions"]] == ["Owner's work"]
    row = mine["sessions"][0]
    assert row["state"] == "waiting" and row["permissions"][0]["request_id"] == "p1"
    assert "arguments" not in row["permissions"][0] and row["diff"] is None and row["agents"] == 0
    assert mine["batches"][0]["id"] == "b1" and mine["batches"][0]["counts"] == {"queued": 1}
    assert isinstance(mine["now"], (int, float))
    assert [r["title"] for r in theirs["sessions"]] == ["Mario's work"] and theirs["batches"] is None
    assert theirs["sessions"][0]["state"] == "running" and theirs["sessions"][0]["permissions"] == []


def test_nothing_running_answers_an_empty_board(clients):
    _, local, network, mario, _ = clients
    empty = local.get("/api/agent-sessions").json()
    assert empty["sessions"] == [] and empty["batches"] is None                # no batch ran since the start
    assert network.get("/api/agent-sessions", headers=mario).json()["sessions"] == []
    assert network.get("/api/agent-sessions").status_code in (401, 403)     # a network caller must sign in
