"""
"Remind me now and then that ..." (engine/memory/user_actions/asked.py; the owner, 2026-12-15): the request becomes
a real "To do for you" item before the model answers, and CarlEgid shows it again by itself, by code, as a card under
an answer once per interval, or as one notification when the user has not written for a day; until it is done.

The parser (Italian, English and the other languages; a time is a callback, "ricordati che" a memory, a question
nothing), the save and its note line, a temporary chat that keeps nothing, the cards of after_turn (saved, due, done,
snoozed, a scheduled turn), the daily notification, and a MULTI-TURN chat through the real ChatRunner with a fake model.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from engine.memory import user_actions as ua
from engine.memory.user_actions import DONE, OPEN, asked
from tests.unit.memory.test_user_actions import MODEL, drain, offline_runner, text_chunk

OWNER = "bene ricordami ogni tanto che stai aspettando il via per le prove telegram e le prove sulla gpu"


def _settings(hours=6):
    return SimpleNamespace(memory=SimpleNamespace(user_action_remind_hours=hours, user_actions=True))


@pytest.mark.parametrize("text, title, kind", [
    (OWNER, "Stai aspettando il via per le prove telegram e le prove sulla gpu", "now_and_then"),
    ("Ricordami di bere un bicchiere d'acqua ogni giorno.", "Bere un bicchiere d'acqua", "daily"),
    ("ricordami ogni settimana di controllare i backup", "Controllare i backup", "weekly"),
    ("ricordami di chiamare l'idraulico", "Chiamare l'idraulico", "now_and_then"),
    ("Remind me now and then to stretch my back", "Stretch my back", "now_and_then"),
    ("please remind me every day that the plants need water. Thanks!", "The plants need water", "daily"),
    ("Rappelle-moi de temps en temps de sauvegarder la thèse", "Sauvegarder la thèse", "now_and_then"),
    ("Recuérdame de vez en cuando que tengo que renovar el pasaporte", "Tengo que renovar el pasaporte",
     "now_and_then"),
    ("Erinnere mich ab und zu daran, dass die Steuererklärung fällig ist", "Die Steuererklärung fällig ist",
     "now_and_then"),
])
def test_a_reminder_with_no_time_is_understood(text, title, kind):
    found = asked.asked(text, _settings())
    assert found is not None, text
    assert found["title"] == title and found["kind"] == kind
    assert found["every_s"] == {"now_and_then": 6 * 3600, "daily": 86400, "weekly": 7 * 86400}[kind]


@pytest.mark.parametrize("text", [
    "ricordami alle 17 di andare a correre",              # a time: a callback (asked_callback), not this
    "ricordami domani di portare il pacco",
    "remind me in an hour to call the bank",
    "ricordati che sono vegetariano",                     # remember that: a memory
    "mi ricordi cosa abbiamo detto ieri?",                 # a question
    "ricordami cosa ho scritto nella relazione?",
    "ricordamelo",                                        # the hand-off of the previous answer (turn.py)
    "il ricordo di quella estate è bellissimo",
    "",
])
def test_what_is_not_a_reminder_now_and_then(text):
    assert asked.asked(text, _settings()) is None


def test_the_interval_follows_the_setting():
    assert asked.every_s(_settings(2), "now_and_then") == 2 * 3600
    assert asked.every_s(_settings("x"), "now_and_then") == 6 * 3600
    assert asked.every_s(_settings(0), "now_and_then") == 0.5 * 3600         # never more often than half an hour
    assert asked.every_s(_settings(2), "daily") == 86400


def _request(text, **extra):
    fields = {"user_id": None, "autonomous": False, "callback": None, "edit_message_id": None, "regenerate": False}
    return SimpleNamespace(message=text, **{**fields, **extra})


def test_the_request_is_saved_before_the_answer_once(services):
    line = asked.for_turn(services, _request(OWNER), "c1")
    store = ua.user_action_store(services)
    items = store.list(None, OPEN)
    assert len(items) == 1
    item = items[0]
    assert item["title"] == "Stai aspettando il via per le prove telegram e le prove sulla gpu"
    assert item["priority"] == "high" and item["origin"] == "user_request" and item["remind_every_s"] == 6 * 3600
    assert item["last_mentioned_at"] is not None                     # this turn's confirmation is its first mention
    assert "[Reminder saved by CarlEgid]" in line and item["title"] in line and "every 6 hours" in line
    assert "never promise another time" in line
    asked.for_turn(services, _request(OWNER), "c2")                  # said again: the same item, no duplicate
    assert len(store.list(None, OPEN)) == 1
    # an item that existed without a reminder gets one
    plain, _ = store.create(None, "Chiamare l'idraulico", status=OPEN)
    asked.for_turn(services, _request("ricordami ogni giorno di chiamare l'idraulico"), "c3")
    assert store.get(plain["id"])["remind_every_s"] == 86400


def test_nothing_is_saved_when_it_should_not(services):
    store = ua.user_action_store(services)
    for request in (_request(OWNER, autonomous=True), _request("ricordami alle 17 di correre"),
                    _request("ciao"), SimpleNamespace(message=OWNER, user_id=None, regenerate=True)):
        assert asked.for_turn(services, request, "c1") == ""
    services.settings.memory.user_actions = False
    assert asked.for_turn(services, _request(OWNER), "c1") == ""
    assert store.list(None, OPEN) == []


def test_a_temporary_chat_keeps_no_reminder_and_says_so(services, monkeypatch):
    from engine.core import temporary_scope

    monkeypatch.setattr(temporary_scope, "active", lambda: True)
    line = asked.for_turn(services, _request(OWNER), "c1")
    assert "[Reminder NOT saved]" in line and "temporary chat" in line
    assert ua.user_action_store(services).list(None, OPEN) == []


def _chat(services, *pairs):
    conversation_id = services.conversations.create_conversation()["id"]
    for role, text in pairs:
        services.conversations.add_message(conversation_id, role, text)
    return conversation_id


def test_the_cards_saved_then_due_then_never_once_done(services):
    events = []

    async def emit(event):
        events.append({"type": event.type, **event.data})

    store = ua.user_action_store(services)
    asked.for_turn(services, _request(OWNER), "c1")
    item = store.list(None, OPEN)[0]
    cid = _chat(services, ("user", OWNER), ("assistant", "Va bene, te lo ricorderò."))
    asyncio.run(ua.after_turn(services, cid, None, OWNER, "Va bene, te lo ricorderò.", emit))
    cards = [e["file"] for e in events if e["type"] == "attachment"]
    assert [(c["action_id"], c["reminder"]) for c in cards] == [(item["id"], "saved")]
    stored = services.conversations.list_messages(cid)[-1]["attachments"]
    assert stored[-1]["reminder"] == "saved" and stored[-1]["kind"] == ua.CARD_KIND

    events.clear()                                       # the next turn, within the interval: nothing
    asyncio.run(ua.after_turn(services, cid, None, "e il meteo?", "Sole.", emit))
    assert events == []
    store.update(item["id"], last_mentioned_at=time.time() - 7 * 3600)    # the interval has passed
    asyncio.run(ua.after_turn(services, cid, None, "e il meteo?", "Sole.", emit, reminders=False))
    assert events == []                                  # a scheduled turn: the user is not there
    asyncio.run(ua.after_turn(services, cid, None, "e il meteo?", "Sole.", emit))
    assert [e["file"]["reminder"] for e in events] == ["due"]
    events.clear()
    asyncio.run(ua.after_turn(services, cid, None, "altro?", "No.", emit))
    assert events == []                                  # once per interval
    store.update(item["id"], last_mentioned_at=time.time() - 7 * 3600)
    store.snooze(item["id"], days=1)
    asyncio.run(ua.after_turn(services, cid, None, "altro?", "No.", emit))
    assert events == []                                  # snoozed
    store.update(item["id"], snoozed_until=None)
    store.set_status(item["id"], DONE)
    asyncio.run(ua.after_turn(services, cid, None, "altro?", "No.", emit))
    assert events == []                                  # done: never again


def test_a_reminder_not_shown_for_a_day_becomes_one_notification(services):
    store = ua.user_action_store(services)
    asked.for_turn(services, _request(OWNER), "c1")
    item = store.list(None, OPEN)[0]
    now = time.time()
    assert ua.due_reminders(store, now) == []                       # just shown in the chat
    store.update(item["id"], last_mentioned_at=now - 25 * 3600)
    assert [i["id"] for i in ua.due_reminders(store, now)] == [item["id"]]
    store.touch([item["id"]], "last_reminded_at")
    assert ua.due_reminders(store, time.time()) == []               # once a day at most
    sent = []
    services.scheduler = SimpleNamespace(tasks=SimpleNamespace(notify=lambda *args: sent.append(args)))
    store.update(item["id"], last_reminded_at=now - 25 * 3600)
    assert asyncio.run(ua.send_due_reminders(services, now)) == 1
    assert sent and "Stai aspettando il via" in sent[0][1]


def test_multi_turn_the_reminder_is_saved_confirmed_and_shown_again(services):
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake = offline_runner(services)
    store = ua.user_action_store(services)

    def request(conversation_id, text):
        return ChatTurnRequest(conversation_id=conversation_id, message=text, model=MODEL, language="it")

    fake.script = [text_chunk("Fatto: te lo ricorderò ogni tanto.")]
    first = asyncio.run(drain(runner.stream_turn(request(None, OWNER))))
    assert not [e for e in first if e["type"] == "error"] and first[-1]["type"] == "done"
    items = store.list(None, OPEN)
    assert len(items) == 1 and items[0]["remind_every_s"] == 6 * 3600
    seen = "\n".join(str(m.get("content") or "") for m in fake.requests[-1])
    assert "[Reminder saved by CarlEgid]" in seen and items[0]["title"] in seen     # the model knows it is saved
    cards = [e["file"] for e in first if e["type"] == "attachment" and e["file"].get("kind") == ua.CARD_KIND]
    assert [c.get("reminder") for c in cards] == ["saved"]

    cid = next(e["conversation"]["id"] for e in first if e["type"] == "conversation")
    fake.script = [text_chunk("Ok.")]
    second = asyncio.run(drain(runner.stream_turn(request(cid, "Dimmi una curiosità sui gatti"))))
    assert not [e for e in second if e["type"] == "attachment" and e["file"].get("kind") == ua.CARD_KIND]

    store.update(items[0]["id"], last_mentioned_at=time.time() - 7 * 3600)          # hours later
    fake.script = [text_chunk("Ecco.")]
    third = asyncio.run(drain(runner.stream_turn(request(cid, "E sui cani?"))))
    assert third[-1]["type"] == "done"
    shown = [e["file"] for e in third if e["type"] == "attachment" and e["file"].get("kind") == ua.CARD_KIND]
    assert [(c["action_id"], c.get("reminder")) for c in shown] == [(items[0]["id"], "due")]
