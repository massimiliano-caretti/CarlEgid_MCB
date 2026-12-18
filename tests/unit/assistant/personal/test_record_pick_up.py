"""
"Picking up where you left off" in the morning briefing (engine/assistant/personal/pick_up.py, routes_briefing.py,
memory.briefing_pick_up): cards from interrupted work, open to-dos, recent chats and memory interests, built without a
model; thumbs up/down as topic preferences that filter the next briefing; per-user data; idle refresh through the
scheduler; with the setting off the briefing run is unchanged (report, attachments, nothing stored).
"""

from __future__ import annotations

import json
import pytest
from fastapi.testclient import TestClient

from engine.assistant.personal import pick_up
from engine.assistant.personal.pick_up import BRIEFING_TITLE, CARD_KIND, add_to_briefing, build_cards, pick_up_store


class FakeJournal:
    def __init__(self, interrupted: dict):
        self.interrupted = interrupted            # user_id -> [info]

    def interrupted_for_user(self, user_id):
        return self.interrupted.get(user_id, [])


def with_scheduler(services):
    from engine.assistant.scheduler.scheduler_service import SchedulerService
    from engine.assistant.scheduler.task_store import TaskStore

    if services.scheduler is None:
        services.scheduler = SchedulerService(services, TaskStore(services.database))
    return services.scheduler


def chat_with_topics(services, user_id, title, topics, summary=""):
    chat = services.conversations.create_conversation(user_id=user_id, title=title)
    services.conversations.add_message(chat["id"], "user", "hello")
    services.chat_topics._save(chat["id"], topics, summary, "model", "1:1")
    return chat


@pytest.fixture()
def turned_on(services):
    services.settings.memory.briefing_pick_up = True
    yield services
    services.settings.memory.briefing_pick_up = False


def test_cards_come_from_the_users_own_chats_todos_and_interrupted_work(turned_on):
    services = turned_on
    budget = chat_with_topics(services, None, "Budget 2027", ["budget", "spreadsheet"], "Drafted the 2027 budget")
    stopped = chat_with_topics(services, None, "Refactor parser", ["parser"], "")
    other_user = chat_with_topics(services, "someone-else", "Secret plans", ["secret"], "not yours")
    services.turn_journal = FakeJournal({None: [{"conversation_id": stopped["id"], "request": "refactor the parser"}],
                                         "someone-else": [{"conversation_id": other_user["id"], "request": "x"}]})
    from engine.memory.user_actions import user_action_store
    user_action_store(services).create(None, "Install the printer driver", command="sudo apt install cups")
    user_action_store(services).create("someone-else", "Their own task")

    cards = build_cards(services, None)
    kinds = [(card["kind"], card["title"]) for card in cards]
    assert kinds[0] == ("interrupted", "Refactor parser")                  # interrupted work first
    assert ("todo", "Install the printer driver") in kinds
    assert ("chat", "Budget 2027") in kinds
    assert all(card["title"] not in ("Secret plans", "Their own task") for card in cards)
    assert sum(1 for kind, _ in kinds if kind == "chat" and _ == "Refactor parser") == 0   # not twice
    budget_card = next(card for card in cards if card["title"] == "Budget 2027")
    assert budget_card["text"] == "Drafted the 2027 budget" and budget_card["conversation_id"] == budget["id"]
    assert len(cards) <= pick_up.MAX_CARDS and len({card["id"] for card in cards}) == len(cards)


def test_at_most_five_cards_and_automation_chats_left_out(turned_on):
    services = turned_on
    for number in range(8):
        chat_with_topics(services, None, f"Topic {number}", [f"topic{number}"])
    chat_with_topics(services, None, "⏰ Morning briefing", ["briefing"])
    cards = build_cards(services, None)
    assert len(cards) == 3                                         # recent chats: at most 3 of the 5 places
    assert all(not card["title"].startswith("⏰") for card in cards)


def test_memory_interests_rank_matching_chats_higher(turned_on):
    services = turned_on
    chat_with_topics(services, None, "Astronomy night", ["astronomy", "telescope"])
    for number in range(3):
        chat_with_topics(services, None, f"Newer chat {number}", [f"misc{number}"])     # more recent
    assert build_cards(services, None)[0]["title"] != "Astronomy night"
    services.long_term_memory.list_all = lambda user_id=None: [
        {"type": "user", "name": "interests", "description": "The user loves astronomy", "content": ""}]
    assert build_cards(services, None)[0]["title"] == "Astronomy night"


def test_thumbs_down_filters_and_thumbs_up_boosts_the_next_briefing(turned_on):
    services = turned_on
    chat_with_topics(services, None, "Football results", ["football"])
    chat_with_topics(services, None, "Garden plants", ["garden"])
    store = pick_up_store(services)
    cards = build_cards(services, None)
    store.mark_shown(None, cards)
    football = next(card for card in cards if card["title"] == "Football results")
    garden = next(card for card in cards if card["title"] == "Garden plants")
    assert store.vote(None, football["id"], "down")["preferences"] == {"football": -1}
    assert [card["title"] for card in build_cards(services, None)] == ["Garden plants"]
    # Taking the vote back restores the card; a thumbs up ranks a topic higher
    assert store.vote(None, football["id"], None)["preferences"] == {}
    store.vote(None, football["id"], "up")
    assert build_cards(services, None)[0]["title"] == "Football results"
    assert store.vote(None, "not-shown", "up") is None
    assert store.vote("someone-else", garden["id"], "down") is None          # a card shown to another user


@pytest.mark.asyncio
async def test_briefing_run_gets_the_section_only_when_on(services):
    chat_with_topics(services, None, "Budget 2027", ["budget"], "Drafted")
    briefing_chat = services.conversations.create_conversation(user_id=None, title="⏰ Morning briefing")
    answer = services.conversations.add_message(briefing_chat["id"], "assistant", "Good morning")
    task = {"kind": "agent_task", "title": BRIEFING_TITLE, "user_id": None}

    # On by default; off: the report and the answer are unchanged, nothing stored
    assert services.settings.memory.briefing_pick_up is True
    services.settings.memory.briefing_pick_up = False
    assert await add_to_briefing(services, task, briefing_chat["id"], "Report") == "Report"
    assert services.conversations.get_message(answer["id"])["attachments"] == []
    assert not (services.settings.paths.data_dir / "pick_up.json").exists()

    services.settings.memory.briefing_pick_up = True
    try:
        other = {"kind": "agent_task", "title": "Summarise the email", "user_id": None}
        assert await add_to_briefing(services, other, briefing_chat["id"], "Report") == "Report"
        report = await add_to_briefing(services, task, briefing_chat["id"], "Report")
        assert report.startswith("Report\n\nPicking up where you left off:\n- ") and "Budget 2027" in report
        [card] = services.conversations.get_message(answer["id"])["attachments"]
        assert card["kind"] == CARD_KIND and card["cards"][0]["title"] == "Budget 2027"
        assert card["cards"][0]["id"] in pick_up_store(services).user(None)["shown"]
        # An Italian briefing gets the Italian header (review 2026-10-29: it was always English)
        italian = await add_to_briefing(services, task, briefing_chat["id"],
                                        "Ecco il riepilogo di oggi: non hai riunioni e il tempo è bello.")
        assert "\n\nRiprendi da dove avevi lasciato:\n- " in italian and "Picking up" not in italian
    finally:
        services.settings.memory.briefing_pick_up = False


@pytest.mark.asyncio
async def test_idle_refresh_through_the_scheduler_job(services):
    with_scheduler(services).tasks.create(None, BRIEFING_TITLE, "agent_task", "brief me", "daily", {"time": "07:30"})
    chat_with_topics(services, None, "Budget 2027", ["budget"])
    services.settings.memory.briefing_pick_up = False
    assert await pick_up.refresh_all(services) == 0                  # off: nothing computed
    services.settings.memory.briefing_pick_up = True
    try:
        services.residency = type("Busy", (), {"is_idle": lambda self: False})()
        assert await pick_up.refresh_all(services) == 0              # a turn is running: later
        services.residency = None
        assert await pick_up.refresh_all(services) == 1
        stored = pick_up_store(services).user(None)
        assert [card["title"] for card in stored["cards"]] == ["Budget 2027"] and stored["generated_at"]
        assert pick_up.briefing_users(services) == [None]
    finally:
        services.settings.memory.briefing_pick_up = False


@pytest.mark.asyncio
async def test_scheduler_run_of_the_briefing_passes_the_report_through(services, monkeypatch):
    """The scheduler hook: off = the delivered report is exactly the agent's; on = with the section."""
    from engine.assistant.scheduler import scheduler_service

    chat_with_topics(services, None, "Budget 2027", ["budget"])
    briefing_chat = services.conversations.create_conversation(user_id=None, title="⏰ Morning briefing")
    services.conversations.add_message(briefing_chat["id"], "assistant", "Good morning")
    task = with_scheduler(services).tasks.create(None, BRIEFING_TITLE, "agent_task", "brief me", "daily", {"time": "07:30"})
    delivered = []

    async def fake_run(task, running):
        return briefing_chat["id"], "Good morning"

    async def fake_deliver(services_, task_, title, report, conversation_id):
        delivered.append(report)

    monkeypatch.setattr(services.scheduler, "run_agent_task", fake_run)
    monkeypatch.setattr(scheduler_service, "deliver_result", fake_deliver)
    services.settings.memory.briefing_pick_up = False
    await services.scheduler._run_user_task(task)
    services.settings.memory.briefing_pick_up = True
    try:
        await services.scheduler._run_user_task(task)
    finally:
        services.settings.memory.briefing_pick_up = False
    assert delivered[0] == "Good morning"
    assert delivered[1].startswith("Good morning\n\nPicking up where you left off:") and "Budget 2027" in delivered[1]


# --------------------------------------------------------------------------- #
# Routes: per user
# --------------------------------------------------------------------------- #

def test_routes_are_per_user(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        token = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        network, mario = TestClient(app, client=("192.168.1.50", 50000)), {"Authorization": f"Bearer {token}"}
        services = app.state.services
        services.settings.memory.briefing_pick_up = False
        assert local.get("/api/briefing/pick-up").json() == {"enabled": False, "cards": [], "votes": {}}
        services.settings.memory.briefing_pick_up = True
        try:
            chat_with_topics(services, None, "Budget 2027", ["budget"])
            store = pick_up_store(services)
            cards = build_cards(services, None)
            store.save_cards(None, cards)
            store.mark_shown(None, cards)
            card_id = next(card["id"] for card in cards if card["kind"] == "chat")
            shown = local.get("/api/briefing/pick-up").json()["cards"]
            assert [c["title"] for c in shown if c["kind"] == "chat"] == ["Budget 2027"]
            assert network.get("/api/briefing/pick-up", headers=mario).json()["cards"] == []
            assert network.post(f"/api/briefing/pick-up/{card_id}/feedback", json={"vote": "down"},
                                headers=mario).status_code == 404
            assert local.post(f"/api/briefing/pick-up/{card_id}/feedback", json={"vote": "sideways"}).status_code == 400
            voted = local.post(f"/api/briefing/pick-up/{card_id}/feedback", json={"vote": "up"})
            assert voted.status_code == 200 and voted.json()["preferences"] == {"budget": 1}
            assert local.get("/api/briefing/pick-up").json()["votes"] == {card_id: "up"}
            stored = json.loads((services.settings.paths.data_dir / "pick_up.json").read_text(encoding="utf-8"))
            assert list(stored["users"]) == [pick_up.OWNER_KEY]
        finally:
            services.settings.memory.briefing_pick_up = False


def test_briefing_creation_is_unchanged():
    """The briefing task keeps its title and prompt (the section is added after the run, never to the prompt)."""
    from engine.api.routes.chat import tasks as routes_tasks

    assert routes_tasks.BRIEFING_TITLE == "Morning briefing" == BRIEFING_TITLE
    assert "Picking up" not in routes_tasks.BRIEFING_PROMPT
