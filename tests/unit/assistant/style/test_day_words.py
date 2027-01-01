"""engine/assistant/style/day_words.py: the hour and the day a line lives in (wishes, weekdays)."""

from __future__ import annotations

from datetime import datetime

import pytest

from engine.assistant.style import day_words


def at(hour: int, day: int = 7) -> datetime:
    return datetime(2026, 11, day, hour, 30)             # 7 November 2026 is a Saturday


@pytest.mark.parametrize("text, hour, expected", [
    ("Buonanotte!", 8, "Buona giornata!"),
    ("buona serata a te", 12, "buona giornata a te"),
    ("Good night", 9, "Have a nice day"),
    ("have a nice day", 22, "good night"),
    ("buona mattinata", 15, "buon pomeriggio"),
    ("buon pomeriggio", 14, "buon pomeriggio"),
    ("buon riposo", 3, "buon riposo"),
    ("Ti auguro una dolce notte", 9, "Ti auguro una dolce giornata"),
    ("che la tua serata sia bella", 10, "che la tua giornata sia bella"),
    ("goditi la serata", 18, "goditi la serata"),
    ("Disse \"buonanotte\" e poi buonanotte", 10, "Disse \"buonanotte\" e poi buona giornata"),
    ("", 10, ""),
])
def test_a_wish_of_the_wrong_hour_becomes_the_one_of_this_hour(text, hour, expected):
    assert day_words.wishes(text, at(hour)) == expected


def test_the_wish_of_each_hour():
    assert [day_words.wish_of(hour) for hour in (5, 13, 16, 20, 2)] == [
        "buona giornata", "buon pomeriggio", "buona serata", "buonanotte", "buonanotte"]
    assert day_words.wish_of(14, english=True) == "have a nice afternoon"


@pytest.mark.parametrize("text, expected", [
    ("Buon venerdì!", "Buon sabato!"),
    ("domani comincia un altro venerdì di saldi", "domani comincia un'altra domenica di saldi"),
    ("venerdì 7 novembre", "sabato 7 novembre"),
    ("ieri era lunedì", "ieri era venerdì"),
    ("oggi è venerdì", "oggi è sabato"),
    ("oggi è sabato", "oggi è sabato"),
    ("Happy Friday", "Happy Saturday"),
    ("today is Monday", "today is Saturday"),
    ("tomorrow is Friday", "tomorrow is Sunday"),
    ("questo venerdì andremo al mare", "questo venerdì andremo al mare"),
    ("nessun giorno qui", "nessun giorno qui"),
])
def test_a_weekday_tied_to_today_tomorrow_yesterday_or_a_date_is_the_calendar_s(text, expected):
    assert day_words.weekdays(text, at(10)) == expected


def test_this_saturday_said_on_a_sunday_is_this_sunday_but_never_a_plan():
    sunday = at(10, day=8)
    assert day_words.weekdays("questo sabato mattina", sunday) == "questa domenica mattina"
    assert day_words.weekdays("questo sabato mattina", at(10)) == "questo sabato mattina"
