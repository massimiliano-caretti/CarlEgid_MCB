"""A promise for "domani" never scheduled."""

from __future__ import annotations

from datetime import datetime

from engine.agents.loop.capability_check import PROMISE
from engine.assistant.scheduler.asked_callback import asked


def test_a_day_without_a_clock_is_scheduled_and_the_promise_of_it_seen():
    now = datetime(2026, 11, 6, 19, 57).astimezone()
    previous = datetime(2026, 11, 6, 17, 15).astimezone()
    sentence = "domani ricordami tu di portare la chitarra a riparare, che me ne dimentico sempre"
    assert asked(sentence, now, previous)["at"] == datetime(2026, 11, 7, 17, 15).astimezone()
    assert asked(sentence, now) is None                                          # no time known: the model asks
    assert asked("svegliami domani mattina", now)["at"].hour == 9
    assert asked("domani sera ricordami di chiamare Paola", now)["at"].hour == 20
    assert asked("mi chiamo Alex", now, previous) is None
    assert PROMISE.search("Va bene, domani ti chiamo per la chitarra!")
