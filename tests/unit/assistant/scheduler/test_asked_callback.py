"""A message that asks to be written to at a time becomes a callback before the model answers (live 2026-11-06)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from engine.assistant.scheduler import asked_callback, callbacks
from tests.unit.assistant.scheduler.test_callbacks import _answer, _runner, _scheduler
from tests.unit.agents.chat.test_workflow_examples import MODEL
from tests.unit.domains.framework.test_framework_on_demand import _requests, _turn

NOW = datetime(2026, 11, 6, 15, 22).astimezone()
LIVE = ("vorrei andare a correre verso le 17 o 18 ma non so se ne avrò voglia se ti va e ti ricordi rimettimelo in "
        "mente fammi un po da quella che mi incita ad andare a correre")


@pytest.mark.parametrize("message, at", [
    (LIVE, "17:30"),
    ("voglio che a scelta tua quando puoi tra le 17 e le 18 ti ricordi di scrivermi e di incitarmi", "17:30"),
    ("richiamami tra dieci minuti", "15:32"),
    ("scrivimi tra mezz'ora", "15:52"),
    ("remind me at 5 pm to call Anna", "17:00"),
    ("ricordami alle 18:15 di chiamare Paola", "18:15"),
    ("ping me in 2 hours", "17:22"),
])
def test_a_request_with_a_time(message, at):
    found = asked_callback.asked(message, NOW)
    assert found and found["at"].strftime("%H:%M") == at


@pytest.mark.parametrize("message", ["ciao come stai", "alle 17 vado a correre", "ricordami di comprare il pane",
                                     "mi ricordi il nome di quel film?"])
def test_no_request_or_no_time(message):
    assert asked_callback.asked(message, NOW) is None


def test_a_time_already_past_is_the_next_one():
    assert asked_callback.asked("ricordami alle 9", NOW)["at"].strftime("%d %H:%M") == "06 21:00"
    assert asked_callback.asked("ricordami alle 10:00", NOW.replace(hour=23))["at"].strftime("%d %H") == "07 10"


EARLY = datetime(2026, 11, 11, 5, 23).astimezone()      # L5 2026-11-11, the request at 05:23


@pytest.mark.parametrize("message, at", [
    ("ricordami tra 3 giorni alle 9:00 di comprare il pane", "14/11 09:00"),   # had been today 09:00
    ("ricordami domani alle 9", "12/11 09:00"),                                # before 9: still tomorrow
    ("ricordami dopodomani tra le 17 e le 18", "13/11 17:30"),
    ("ricordami tra una settimana alle 18:30", "18/11 18:30"),
    ("remind me in 2 days at 5 pm", "13/11 17:00"),
    ("ricordami stasera alle 9", "11/11 21:00"),
    ("ricordami domani pomeriggio alle 3", "12/11 15:00"),
    ("ricordami domani mattina alle 8", "12/11 08:00"),
    ("ricordami domani sera", "12/11 20:00"),
    ("ricordami alle 9", "11/11 09:00"),
    ("ricordami tra 10 minuti", "11/11 05:33"),
])
def test_a_named_day_with_a_clock_is_that_clock_on_that_day(message, at):
    assert asked_callback.asked(message, EARLY)["at"].strftime("%d/%m %H:%M") == at


def test_a_day_count_without_a_clock_is_asked_by_the_model():
    assert asked_callback.asked("ricordami tra 3 giorni di comprare il pane", EARLY) is None


def test_the_live_request_is_scheduled_before_she_answers_and_no_note_is_needed(services, tmp_path, monkeypatch):
    runner, fake, seen = _runner(services, tmp_path, monkeypatch)
    scheduler = _scheduler(services, runner)
    chat = services.conversations.create_conversation(model=MODEL)
    then = datetime.now() + timedelta(minutes=40)
    soon = then.strftime("%H:%M")
    shown = soon if then.date() == datetime.now().date() else then.strftime("%d/%m %H:%M")  # after midnight: the date too
    start = len(seen)
    _turn(runner, fake, chat, f"ricordami alle {soon} di andare a correre",
          scripts=[_answer("Va bene, ti scrivo io a quell'ora!")])
    requests = _requests(seen, start)
    assert len(requests) == 1                                                  # no promise note: it is set
    assert "A callback is now scheduled in this chat for " + shown in json.dumps(requests[0]["messages"],
                                                                                ensure_ascii=False)
    task = callbacks.pending(services, None, chat["id"])
    assert task and task["kind"] == "callback" and "correre" in task["prompt"]
    _turn(runner, fake, chat, "ricordami alle " + soon + " di andare a correre", scripts=[_answer("Fatto.")])
    assert len([item for item in scheduler.tasks.list(None) if item["kind"] == "callback" and item["enabled"]]) == 1


def test_a_network_user_or_an_autonomous_turn_never_schedules(services):
    from types import SimpleNamespace

    _scheduler(services)
    chat = services.conversations.create_conversation(model=MODEL)
    for request in (SimpleNamespace(message="richiamami tra dieci minuti", restricted=True, user_id="u"),
                    SimpleNamespace(message="richiamami tra dieci minuti", restricted=False, autonomous=True)):
        assert asked_callback.for_turn(services, request, chat["id"]) == ""
    assert callbacks.pending(services, None, chat["id"]) is None


def test_writing_hours_before_its_time_never_cancels_a_callback(services):
    _scheduler(services)
    chat = services.conversations.create_conversation(model=MODEL)
    asked = (datetime.now().astimezone() - timedelta(minutes=5)).isoformat(timespec="seconds")
    services.conversations.add_message(chat["id"], "user", "intanto ti racconto del pranzo")
    later = (datetime.now().astimezone() + timedelta(hours=2)).isoformat(timespec="seconds")
    soon = (datetime.now().astimezone() + timedelta(minutes=10)).isoformat(timespec="seconds")
    assert not callbacks.came_back(services, chat["id"], asked, later)        # 2 h before it: still due
    assert callbacks.came_back(services, chat["id"], asked, soon)             # near its time: he came back
    assert callbacks.came_back(services, chat["id"], asked)                   # no time known: as before


def test_a_long_personal_message_is_not_a_complex_task():
    """#8 live 2026-11-06: 64 words about a birthday lunch got the complex-task mode (plan, verification)."""
    from engine.agents.strategy import difficulty, turn_classification

    decision = difficulty.estimate_difficulty("abbiamo pranzato in un piccolo locale vicino casa di mia zia e "
                                              "festeggiato li con dolci, dopo pranzo, io ho mangiato un po troppo e "
                                              "mi sento pieno " + LIVE)
    assert decision.reason == "long_message" and decision.effort == "normal"
    assert not turn_classification.complex_task_of(False, False, {}, decision)
