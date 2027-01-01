"""
Results inbox (engine/assistant/scheduler/inbox.py, engine/api/routes/integrations/inbox.py): every unattended run is
one item the person finds when back.

  - the store: items per user, unread count, read marks, a draft claimed once (two clicks never both win);
  - an item for each kind of unattended run: a scheduled task, a task started by its event, a failed run, a "Run now",
    the inbound trigger's run, a turn woken by a background task, a forge watcher review;
  - the route: typed answer with the unread count, a person sees only their own items (a network user none of the
    owner's), only a draft can be dismissed.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.assistant.scheduler import scheduler_service
from engine.assistant.scheduler.inbox import DRAFT, InboxStore
from engine.assistant.scheduler.scheduler_service import SchedulerService
from engine.assistant.scheduler.task_store import TaskStore

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)


def _scheduler(services):
    services.scheduler = SchedulerService(services, TaskStore(services.database))
    return services.scheduler


def _agent_task(scheduler, schedule_type="daily", schedule=None):
    return scheduler.tasks.create(None, "Morning digest", "agent_task", "summarise the news", schedule_type,
                                  schedule or {"time": "08:00"})


# --------------------------------------------------------------------------- #
# The store
# --------------------------------------------------------------------------- #

def test_the_store_keeps_items_per_user_with_their_read_marks(services):
    inbox = InboxStore(services.database)
    mine = inbox.add(None, "Digest", "scheduled", "completed", "c1", detail="ok")
    inbox.add("someone", "Theirs", "triggered", "completed")
    draft = inbox.add(None, "Reply to #4", "forge_bot", DRAFT, payload={"body": "hi"})
    assert [item["id"] for item in inbox.list(None)] == [draft["id"], mine["id"]]
    assert inbox.unread(None) == 2 and inbox.unread("someone") == 1
    inbox.mark_read(None, [mine["id"]])
    assert inbox.unread(None) == 1 and inbox.get(mine["id"])["read"] is True
    assert inbox.get(draft["id"])["payload"] == {"body": "hi"}
    assert inbox.claim(draft["id"])["status"] == "posting"
    assert inbox.claim(draft["id"]) is None                                 # a second click loses
    assert inbox.update(draft["id"], status="posted", payload={"url": "u"})["payload"] == {"body": "hi", "url": "u"}
    with pytest.raises(ValueError):
        inbox.add(None, "x", "nowhere", "completed")


# --------------------------------------------------------------------------- #
# One item per kind of unattended run
# --------------------------------------------------------------------------- #

def test_a_scheduled_run_a_triggered_run_and_a_failure_land_in_the_inbox(services, monkeypatch):
    scheduler = _scheduler(services)

    async def run_agent_task(task, running):
        if "fail" in task["prompt"]:
            raise RuntimeError("model unavailable")
        return "chat-1", "Three headlines."
    scheduler.run_agent_task = run_agent_task

    async def detect(services_, task, restricted):
        return "New file: report.pdf", {"seen": {}}
    monkeypatch.setattr(scheduler_service, "detect_event", detect)

    asyncio.run(scheduler._run_user_task(_agent_task(scheduler)))
    event_task = _agent_task(scheduler, "event", {"event": "webpage", "url": "https://example.org"})
    asyncio.run(scheduler._run_user_task(event_task))
    failing = scheduler.tasks.create(None, "Broken", "agent_task", "fail please", "daily", {"time": "09:00"})
    asyncio.run(scheduler._run_user_task(failing))
    reminder = scheduler.tasks.create(None, "Call mum", "reminder", "", "daily", {"time": "10:00"})
    asyncio.run(scheduler._run_user_task(reminder))                         # a reminder is not a run

    items = {item["task_id"]: item for item in scheduler.inbox.list(None)}
    assert len(items) == 3
    first = next(item for item in items.values() if item["source"] == "scheduled" and item["status"] == "completed")
    assert first["conversation_id"] == "chat-1" and first["detail"] == "Three headlines." and first["read"] is False
    assert items[event_task["id"]]["source"] == "triggered" and items[event_task["id"]]["status"] == "completed"
    assert items[failing["id"]]["status"] == "failed" and "model unavailable" in items[failing["id"]]["detail"]


def test_run_now_and_the_inbound_trigger_land_in_the_inbox(services):
    from engine.assistant.scheduler.automations import run_saved_now

    scheduler = _scheduler(services)

    async def run_agent_task(task, running):
        return task["conversation_id"], "Done by hand."
    scheduler.run_agent_task = run_agent_task
    task = scheduler.tasks.create(None, "Backup check", "agent_task", "check the backups", "manual", {})

    async def both():
        run_saved_now(services, task)
        run_saved_now(services, {**task, "id": "other-run"}, source="triggered")
        while scheduler._job_tasks:
            await asyncio.sleep(0.01)
    asyncio.run(both())
    sources = sorted(item["source"] for item in scheduler.inbox.list(None))
    assert sources == ["manual", "triggered"]
    assert all(item["status"] == "completed" and item["conversation_id"] for item in scheduler.inbox.list(None))


def test_a_turn_woken_by_a_background_task_lands_in_the_inbox(services):
    from engine.agents.chat.background_wake import BackgroundWake

    scheduler = _scheduler(services)
    chat = services.conversations.create_conversation(title="Build the site")
    services.conversations.add_message(chat["id"], "assistant", "The build passed.")
    wake = BackgroundWake(services, SimpleNamespace(is_busy=lambda conversation_id: False))
    wake._woken.add(chat["id"])
    wake._woken_by[chat["id"]] = None
    wake._woken_turn_ended(chat["id"])
    [item] = scheduler.inbox.list(None)
    assert (item["source"], item["status"], item["conversation_id"]) == ("background", "completed", chat["id"])
    assert item["title"] == "Build the site" and item["detail"] == "The build passed."


def test_a_forge_watcher_review_lands_in_the_inbox_as_a_draft(services, tmp_path):
    from tests.unit.integrations.forge.test_forge_watcher import FakeClient, FakeReview, pr, turn_on, watched, watcher_for

    scheduler = _scheduler(services)
    root = watched(services, tmp_path / "repo")
    turn_on(services)
    watcher = watcher_for(services, FakeClient([pr(5, "c" * 40)]), FakeReview(tmp_path / "repo"))
    asyncio.run(watcher.poll(force=True))
    draft = asyncio.run(watcher.review_next())
    [item] = scheduler.inbox.list(None)
    assert item["source"] == "forge_review" and item["status"] == DRAFT
    assert item["payload"] == {"draft_id": draft["id"]} and item["link"].endswith("/pull/5") and root


# --------------------------------------------------------------------------- #
# The route
# --------------------------------------------------------------------------- #

@pytest.fixture()
def api(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as client:
        client.services = application.state.services
        client.app = application
        yield client


def test_the_route_lists_own_items_and_dismisses_only_drafts(api):
    inbox = api.services.scheduler.inbox
    done = inbox.add(None, "Digest", "scheduled", "completed", "c1")
    draft = inbox.add(None, "Reply", "forge_bot", DRAFT)
    answer = api.get("/api/inbox").json()
    assert answer["unread"] == 2 and [item["id"] for item in answer["items"]] == [draft["id"], done["id"]]
    assert api.post("/api/inbox/read", json={"ids": [done["id"]]}).json() == {"ok": True}
    assert api.get("/api/inbox", params={"unread": True}).json()["unread"] == 1
    assert api.post(f"/api/inbox/{done['id']}/dismiss").status_code == 409          # not a draft
    assert api.post(f"/api/inbox/{draft['id']}/dismiss").json()["status"] == "dismissed"

    lan = TestClient(api.app, client=LAN)
    token = lan.post("/api/auth/register", json={"username": "rete", "password": "segreta123-test-passphrase"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert lan.get("/api/inbox", headers=headers).json() == {"items": [], "unread": 0}
    other = inbox.add(None, "Another draft", "forge_bot", DRAFT)
    assert lan.post(f"/api/inbox/{other['id']}/dismiss", headers=headers).status_code == 404
    assert inbox.get(other["id"])["status"] == DRAFT
