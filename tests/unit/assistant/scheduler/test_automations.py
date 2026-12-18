"""
Tests of the automations ("turn this chat into an automation"): proposal from a chat
(fast model mocked), skill + scheduled task linked together, edit, run now, test run,
deletion with or without the skill, owner-only rules for network users.

No model is called: the Ollama chat, the embeddings and the agent run are replaced by fakes.
"""

import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from engine.assistant.scheduler import automations
from engine.assistant.scheduler.schedule_rules import MANUAL_SCHEDULE, next_run_after, validate_schedule

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)

MODEL_REPLY = {
    "name": "Rome weather digest",
    "goal": "Send a short weather summary for a city.",
    "steps": ["Search today's forecast for the city", "Summarise it in three lines"],
    "tools": ["web_search", "not_a_tool"],
    "parameters": [{"name": "City", "description": "where", "default": "Rome"}],
    "schedule": {"type": "weekly", "time": "08:00", "weekdays": [0, 1, 2, 3, 4]},
    "delivery": "email",
}


@pytest.fixture()
def app(isolated_settings, monkeypatch):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL):
        services = application.state.services

        async def no_embedding(text):
            return None

        async def fake_chat(model, messages, tools=None, think=None, options=None):
            return {"content": "Here it is:\n```json\n" + json.dumps(MODEL_REPLY) + "\n```"}

        monkeypatch.setattr(services.skills, "_embed", no_embedding)
        monkeypatch.setattr(services.ollama, "chat", fake_chat)
        yield application


def chat_with_tools(services, user_id=None):
    store = services.conversations
    conversation = store.create_conversation(title="Weather", user_id=user_id)
    store.add_message(conversation["id"], "user", "What's the weather in Rome today?")
    store.add_message(conversation["id"], "assistant", "", tool_calls=[{"id": "1", "name": "web_search", "arguments": {"query": "Rome weather"}}])
    store.add_message(conversation["id"], "tool", "Sunny, 24C", tool_name="web_search", tool_call_id="1", tool_ok=True)
    store.add_message(conversation["id"], "assistant", "Sunny, 24C in Rome.")
    return conversation


def register(client, username):
    response = client.post("/api/auth/register", json={"username": username, "password": "segreta123-test-passphrase"})
    assert response.status_code == 200, response.text
    body = response.json()
    return body["user"], {"Authorization": f"Bearer {body['token']}"}


def automation_body(**overrides):
    body = {"name": "Weather digest", "skill_text": "# Weather\n\nGoal: forecast\n\n## Steps\n1. search",
            "parameters": [{"name": "city", "value": "Rome", "description": "where"}],
            "schedule_type": "daily", "schedule": {"time": "08:00"}, "allowed_tools": ["web_search"], "delivery": "push"}
    body.update(overrides)
    return body


# --------------------------------------------------------------------------- #
# Pure functions
# --------------------------------------------------------------------------- #

def test_parse_and_normalize_proposal():
    assert automations.parse_json_object('text {"a": {"b": 1}} more') == {"a": {"b": 1}}
    assert automations.parse_json_object("no json") == {}
    assert automations.split_schedule({"type": "webpage", "url": "https://x.org"}) == ("event", {"event": "webpage", "url": "https://x.org"})
    messages = [{"role": "user", "content": "check my folder"},
                {"role": "assistant", "content": "", "tool_calls": [{"name": "list_files", "arguments": {}}]}]
    conversation = {"id": "c1", "title": "Folder check"}
    # A model that answered nothing usable: the proposal comes from the chat itself
    fallback = automations.normalize_proposal({}, conversation, messages, {"list_files"}, owner=True)
    assert fallback["name"] == "Folder check" and fallback["steps"] == ["check my folder"]
    assert fallback["schedule_type"] == MANUAL_SCHEDULE and fallback["allowed_tools"] == ["list_files"]
    # Network user: no computer events, no email delivery, no pre-approved tools
    raw = {"schedule": {"type": "event", "event": "email"}, "delivery": "email"}
    restricted = automations.normalize_proposal(raw, conversation, messages, {"list_files"}, owner=False)
    assert restricted["schedule_type"] == MANUAL_SCHEDULE and restricted["delivery"] == "push" and restricted["allowed_tools"] == []


def test_manual_schedule_is_never_due():
    assert validate_schedule(MANUAL_SCHEDULE, {"x": 1}) == {}
    from datetime import datetime
    assert next_run_after(MANUAL_SCHEDULE, {}, datetime.now().astimezone()) is None


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #

def test_proposal_create_edit_run_delete(app, monkeypatch):
    services = app.state.services
    client = TestClient(app, client=LOCAL)
    conversation = chat_with_tools(services)

    proposal = client.post(f"/api/conversations/{conversation['id']}/automation-proposal").json()
    assert proposal["name"] == "Rome weather digest"
    assert proposal["tools"] == ["web_search"] and proposal["allowed_tools"] == ["web_search"]
    assert proposal["parameters"] == [{"name": "city", "description": "where", "value": "Rome"}]
    assert proposal["schedule_type"] == "weekly" and proposal["schedule"]["weekdays"] == [0, 1, 2, 3, 4]
    assert proposal["delivery"] == "email" and "city (default: Rome)" in proposal["skill_text"]

    created = client.post("/api/automations", json=automation_body(source_conversation_id=conversation["id"])).json()
    assert created["kind"] == "agent_task" and created["skill_id"] and created["allowed_tools"] == ["web_search"]
    assert created["parameters"][0]["value"] == "Rome" and created["source_conversation_id"] == conversation["id"]
    skill = services.skills.get(created["skill_id"])
    assert skill["language"] == "procedure" and skill["file_path"].endswith(".md")
    # When the task runs the agent receives the CURRENT skill text
    assert "## Steps" in automations.task_run_prompt(services, created) and "- city: Rome" in created["prompt"]

    edited = client.put(f"/api/automations/{created['id']}", json=automation_body(
        name="Weather digest 2", skill_text="# Weather\n\nGoal: forecast v2", schedule_type=MANUAL_SCHEDULE, schedule={},
        parameters=[{"name": "city", "value": "Milan"}])).json()
    assert edited["title"] == "Weather digest 2" and edited["schedule_type"] == MANUAL_SCHEDULE and edited["next_run_at"] is None
    assert "forecast v2" in services.skills.get(created["skill_id"])["code"]
    assert "- city: Milan" in edited["prompt"]
    details = client.get(f"/api/automations/{created['id']}").json()
    assert details["skill"]["id"] == created["skill_id"]

    # "Run now" (agent mocked): the outcome is recorded, the result notified
    async def fake_run(task, running):
        assert "forecast v2" in task["prompt"]
        return task["conversation_id"], "It is sunny."

    monkeypatch.setattr(services.scheduler, "run_agent_task", fake_run)
    started = client.post(f"/api/automations/{created['id']}/run").json()
    assert started["started"] and services.conversations.get_conversation(started["conversation_id"])
    for _ in range(50):
        if services.scheduler.tasks.get(created["id"])["last_status"] == "completed":
            break
        time.sleep(0.02)
    assert services.scheduler.tasks.get(created["id"])["last_status"] == "completed"
    assert any(n["body"] == "It is sunny." for n in services.scheduler.tasks.notifications(None))

    # Test run of an unsaved proposal
    test = client.post("/api/automations/test", json=automation_body()).json()
    assert test["started"] and test["conversation_id"]

    # Pause / resume of a manual automation keep it enabled-able
    assert client.patch(f"/api/tasks/{created['id']}", json={"enabled": False}).json()["enabled"] is False
    assert client.patch(f"/api/tasks/{created['id']}", json={"enabled": True}).json()["enabled"] is True

    # Delete without the skill, then another one with the skill
    assert client.delete(f"/api/automations/{created['id']}").json() == {"deleted": True, "skill_deleted": False}
    assert services.skills.get(created["skill_id"]) is not None
    second = client.post("/api/automations", json=automation_body()).json()
    assert client.delete(f"/api/automations/{second['id']}?delete_skill=true").json() == {"deleted": True, "skill_deleted": True}
    assert services.skills.get(second["skill_id"]) is None


def test_invalid_schedule_leaves_no_orphan_skill(app):
    services = app.state.services
    client = TestClient(app, client=LOCAL)
    response = client.post("/api/automations", json=automation_body(schedule_type="daily", schedule={"time": "99:00"}))
    assert response.status_code == 400
    assert services.skills.list(None) == []


def test_delivery_notification_does_not_push(app):
    services = app.state.services
    pushed = []
    services.scheduler.tasks.on_notify = lambda *args: pushed.append(args)
    task = {"user_id": None, "delivery": "notification"}
    asyncio.run(automations.deliver_result(services, task, "t", "report", None))
    assert pushed == []
    asyncio.run(automations.deliver_result(services, {"user_id": None}, "t", "report", None))   # ordinary task: push
    assert len(pushed) == 1


def test_network_user_rules(app):
    services = app.state.services
    lan = TestClient(app, client=LAN)
    member, headers = register(TestClient(app, client=LOCAL), "first_admin")    # first local account = owner
    member, headers = register(lan, "network_member")
    conversation = chat_with_tools(services, member["id"])
    other = chat_with_tools(services, None)

    proposal = lan.post(f"/api/conversations/{conversation['id']}/automation-proposal", headers=headers).json()
    assert proposal["owner"] is False and proposal["allowed_tools"] == [] and proposal["delivery"] == "push"
    assert lan.post(f"/api/conversations/{other['id']}/automation-proposal", headers=headers).status_code == 404

    no_tools = {"allowed_tools": []}
    for forbidden in ({"allowed_tools": ["web_search"]}, {**no_tools, "delivery": "email"},
                      {**no_tools, "schedule_type": "event", "schedule": {"event": "folder", "path": "/tmp"}},
                      {**no_tools, "schedule_type": "event", "schedule": {"event": "email"}}):
        response = lan.post("/api/automations", json=automation_body(**forbidden), headers=headers)
        assert response.status_code == 403, forbidden
    assert lan.post("/api/automations/test", json=automation_body(allowed_tools=["web_search"]), headers=headers).status_code == 403
    created = lan.post("/api/automations", json=automation_body(allowed_tools=[], schedule_type="event",
                                                               schedule={"event": "webpage", "url": "https://example.org"}),
                       headers=headers)
    assert created.status_code == 200, created.text
    task_id = created.json()["id"]
    # Somebody else's automation is not visible
    assert TestClient(app, client=LOCAL).get(f"/api/automations/{task_id}").status_code == 404
    assert lan.put(f"/api/automations/{task_id}", json=automation_body(allowed_tools=["web_search"]), headers=headers).status_code == 403
