"""
D6: the morning briefing (/api/tasks/briefing) pre-approves locate_me only for the owner. A network user's briefing
neither pre-approves nor asks for locate_me (it reveals the location of the computer running CarlEgid): the weather
section uses only a city the user wrote down. The owner's briefing is unchanged.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def clients(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})   # first account: admin
        token = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        yield local, TestClient(app, client=("192.168.1.50", 50000)), {"Authorization": f"Bearer {token}"}


def test_owner_briefing_keeps_locate_me(clients):
    from engine.api.routes.chat.tasks import BRIEFING_EMAIL, BRIEFING_PROMPT, BRIEFING_WEATHER

    local, _, _ = clients
    task = local.post("/api/tasks/briefing", json={"time": "07:30"}).json()
    assert "locate_me" in task["allowed_tools"] and "read_email" in task["allowed_tools"]
    # Byte-identical to the prompt before D6 (same text of every section)
    assert task["prompt"] == BRIEFING_PROMPT.format(email=BRIEFING_EMAIL, weather=BRIEFING_WEATHER, news="")
    assert "3. Weather where I am: locate_me, then web_search for today's forecast.\n" in task["prompt"]


def test_network_user_briefing_has_no_server_location(clients):
    _, network, mario = clients
    response = network.post("/api/tasks/briefing", json={"time": "07:30", "topics": "football"}, headers=mario)
    assert response.status_code == 200, response.text
    task = response.json()
    assert "locate_me" not in task["allowed_tools"] and "locate_me" not in task["prompt"]
    assert "read_email" not in task["allowed_tools"]                       # unchanged: the mailbox is the owner's
    assert {"calendar_list_events", "list_scheduled_tasks", "web_search", "fetch_webpage"} <= set(task["allowed_tools"])
    assert "Weather" in task["prompt"] and "football" in task["prompt"]


def test_a_refused_briefing_request_keeps_the_current_briefing(clients):
    from engine.api.routes.chat.tasks import BRIEFING_TITLE

    local, _, _ = clients
    first = local.post("/api/tasks/briefing", json={"time": "07:30"}).json()

    def briefings():
        return [t["id"] for t in local.get("/api/tasks").json() if t["title"] == BRIEFING_TITLE]

    assert local.post("/api/tasks/briefing", json={"time": "07:30", "feeds": ["ftp://x"]}).status_code == 400
    assert local.post("/api/tasks/briefing", json={"time": "not a time"}).status_code == 400
    assert briefings() == [first["id"]]                                    # nothing lost by the refused requests
    second = local.post("/api/tasks/briefing", json={"time": "08:00"}).json()
    assert briefings() == [second["id"]]                                   # a valid request replaces it
