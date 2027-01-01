"""
The agents map's routes (engine/api/routes/chat/agent_map.py, AGM-1): the map and one agent's detail, stop one or
all, a message (inbox, or 409 with the reason), dismiss (409 while it runs), the stream's opening events; a user
connected from the network reaches only the maps of his own chats, the owner every chat's.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from engine.agents.runs import agent_board, agent_runs


@pytest.fixture()
def clients(isolated_settings):
    from engine.main import create_app

    agent_board._BOARDS.clear()
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        mario = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()
        yield local, TestClient(app, client=("192.168.1.50", 50000)), {"Authorization": f"Bearer {mario['token']}"}, \
            mario["user"]["id"], app.state.services
    agent_runs.install(None)
    agent_board._BOARDS.clear()


def agents_of(chat_id: str, user_id: str | None):
    """A running specialist (with an inbox) and a finished explorer on the chat's map."""
    registry = agent_runs.AgentRegistry(None, conversation_id=chat_id, user_id=user_id)
    agent_runs.install(registry)
    with agent_runs.run("explorer", "explorer", "Where is greet?") as done:
        pass
    agent_runs.settle(done, "In greet.py")
    running = registry.start("researcher", "specialist", "Find the docs\nin the wiki")
    registry.record(running)["accepts"] = True
    return registry, running, done


def test_map_detail_stop_message_and_dismiss(clients):
    local, _, _, _, services = clients
    chat = services.conversations.create_conversation(title="Parser work", model="qwen-test")
    registry, running, done = agents_of(chat["id"], None)
    base = f"/api/chat/{chat['id']}/agents"

    shown = local.get(base).json()
    assert shown["root"] == {"id": chat["id"], "title": "Parser work", "model": "qwen-test"}
    assert [(a["id"], a["state"], a["title"]) for a in shown["agents"]] == [
        (done, "finished", "Where is greet?"), (running, "running", "Find the docs")]
    detail = local.get(f"{base}/{running}").json()["agent"]
    assert detail["prompt"] == "Find the docs\nin the wiki" and detail["steps"] == [] and detail["message"] == "inbox"
    assert local.get(f"{base}/nobody").status_code == 404

    assert local.post(f"{base}/{running}/message", json={"text": "the API wiki"}).json() == {"via": "inbox"}
    assert registry.record(running)["inbox"] == ["the API wiki"]
    refused = local.post(f"{base}/{done}/message", json={"text": "more"})
    assert refused.status_code == 409 and "continue" in refused.json()["error"]["message"]

    assert local.delete(f"{base}/{running}").status_code == 409            # still working
    assert local.post(f"{base}/{running}/stop").json() == {"stopped": [running]}
    assert local.get(base).json()["agents"][1]["stopping"] is True
    assert local.post(f"{base}/stop").json() == {"stopped": []}            # asked already
    registry.end(running, agent_runs.STOPPED)
    assert local.delete(f"{base}/{done}").json() == {"dismissed": 1}
    assert local.delete(base).json() == {"dismissed": 1}
    assert local.get(base).json()["agents"] == []


def test_the_stream_opens_with_the_board_and_the_followed_agent(clients, monkeypatch):
    local, _, _, _, services = clients
    chat = services.conversations.create_conversation(title="Stream")
    _, running, _ = agents_of(chat["id"], None)

    async def follow(self, agent_id, disconnected, visible=None, services=None):
        yield self._snapshot(visible)
        yield agent_board.StreamEvent("agent_detail", {"agent": self.detail(self.get(agent_id), services)})

    monkeypatch.setattr(agent_board.AgentBoard, "follow", follow)          # the opening only: no endless stream
    response = local.get(f"/api/chat/{chat['id']}/agents/stream", params={"agent": running})
    assert response.headers["content-type"].startswith("text/event-stream")
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert [e["type"] for e in events] == ["agent_board", "agent_detail"]
    assert len(events[0]["agents"]) == 2 and events[1]["agent"]["id"] == running


def test_a_network_user_sees_only_the_maps_of_his_own_chats(clients):
    local, network, mario, mario_id, services = clients
    owners = services.conversations.create_conversation(title="Owner's")
    his = services.conversations.create_conversation(title="Mario's", user_id=mario_id)
    agents_of(owners["id"], None)
    _, his_running, _ = agents_of(his["id"], mario_id)
    for method, path in (("get", ""), ("get", "/stream"), ("post", "/stop"), ("delete", ""), ("get", "/a1"),
                         ("post", "/a1/stop"), ("delete", "/a1")):
        answer = getattr(network, method)(f"/api/chat/{owners['id']}/agents{path}", headers=mario)
        assert answer.status_code == 404, (path, answer.text)
    refused = network.post(f"/api/chat/{owners['id']}/agents/a1/message", json={"text": "hi"}, headers=mario)
    assert refused.status_code == 404
    assert len(network.get(f"/api/chat/{his['id']}/agents", headers=mario).json()["agents"]) == 2
    assert network.post(f"/api/chat/{his['id']}/agents/{his_running}/stop", headers=mario).json()["stopped"]
    assert len(local.get(f"/api/chat/{his['id']}/agents").json()["agents"]) == 2       # the owner sees every chat


def test_a_chat_without_agents_creates_nothing(clients):
    local, _, _, _, services = clients
    chat = services.conversations.create_conversation(title="Quiet")
    base = f"/api/chat/{chat['id']}/agents"
    assert local.get(base).json()["agents"] == [] and agent_board.existing(chat["id"]) is None
    assert local.get(f"{base}/a1").status_code == 404 and local.post(f"{base}/a1/stop").status_code == 404
    assert local.post(f"{base}/stop").json() == {"stopped": []} and local.delete(base).json() == {"dismissed": 0}
    assert agent_board.existing(chat["id"]) is None                       # only the stream creates a chat's map


def test_a_run_by_its_run_id_takes_a_message_from_its_own_chat_only(clients):
    """POST /api/chat/{id}/runs/{run}/message (engine/agents/delegation/inbox.py): queued for a run at work, the chat
    text for a finished one, 404 for another person's chat or an unknown run, 403 for another user's run."""
    from types import SimpleNamespace

    from engine.agents.delegation import inbox

    local, network, mario, mario_id, services = clients
    inbox.clear()
    owners = services.conversations.create_conversation(title="Owner's")
    his = services.conversations.create_conversation(title="Mario's", user_id=mario_id)
    run = lambda chat, user, restricted: SimpleNamespace(conversation_id=chat["id"], user_id=user,  # noqa: E731
                                                         restricted=restricted)
    base, his_base = f"/api/chat/{owners['id']}/runs", f"/api/chat/{his['id']}/runs"
    with inbox.opened(run(owners, None, False), "coder-1", "coder"), \
            inbox.opened(run(his, mario_id, True), "researcher-1", "researcher"), \
            inbox.opened(run(his, None, False), "coder-2", "coder"):
        assert local.get(f"{base}/coder-1").json() == {"run": "coder-1", "state": "running", "agent": "coder",
                                                       "queued": 0, "delivered": 0}
        sent = local.post(f"{base}/coder-1/message", json={"text": "keep it short"}).json()
        assert sent == {"status": "queued", "run": "coder-1", "agent": "coder"}
        assert local.get(f"{base}/coder-1").json()["queued"] == 1
        assert network.post(f"{base}/coder-1/message", json={"text": "hi"}, headers=mario).status_code == 404
        assert network.get(f"{base}/coder-1", headers=mario).status_code == 404
        assert network.post(f"{his_base}/researcher-1/message", json={"text": "also 2024"},
                            headers=mario).json()["status"] == "queued"
        refused = network.post(f"{his_base}/coder-2/message", json={"text": "rm"}, headers=mario)   # not his run
        assert refused.status_code == 403
        assert local.post(f"{base}/coder-1/message", json={"text": "  "}).status_code == 409
    assert local.post(f"{base}/nobody-1/message", json={"text": "hi"}).status_code == 404
    ended = local.post(f"{base}/coder-1/message", json={"text": "one more"}).json()
    assert ended["status"] == "finished" and ended["text"].startswith("one more\n\n(About the agent run coder-1")
    assert local.get(f"{base}/coder-1").json()["state"] == "finished"
    inbox.clear()
