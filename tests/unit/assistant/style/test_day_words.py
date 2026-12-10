"""engine/assistant/style/day_words.py: the hour and the day a line lives in (wishes, weekdays, dates, seasons)."""

from __future__ import annotations

from datetime import date, datetime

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
    ("domani ci sarà un altro venerdì", "domani ci sarà un'altra domenica"),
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


@pytest.mark.parametrize("text, expected", [
    ("oggi, il 1° novembre", "oggi, l'11 novembre"),
    ("oggi è il 3 novembre", "oggi è l'11 novembre"),
    ("today, the 2 november", "today, the 11 november"),
    ("stasera, dell'8 novembre", "stasera, dell'11 novembre"),
    ("oggi è l'11 novembre", "oggi è l'11 novembre"),
    ("niente date", "niente date"),
])
def test_a_date_said_as_today_s_is_today_s_date(text, expected):
    assert day_words.dates(text, at(10, day=11)) == expected


@pytest.mark.parametrize("text, hour, part", [
    ("il sole tramonta", 8, "evening"), ("il sole tramonta", 19, ""), ("sogni tranquilli", 16, "night"),
    ("ieri sera", 9, ""), ("Buonasera a tutti.", 10, "evening"), ("come stai passando questa sera?", 10, "evening"),
    ("prima che arrivi la notte", 9, "evening"),
])
def test_a_sentence_that_says_it_is_another_part_of_the_day(text, hour, part):
    assert day_words.off_hour(text, at(hour)) == part


def test_the_parts_of_the_day_and_the_labels_of_a_moment():
    assert [day_words.day_part(hour) for hour in (3, 7, 13, 18, 22)] == [
        "night", "morning", "afternoon", "evening", "evening"]
    assert [day_words.fine_part(hour) for hour in (3, 7, 13, 18, 22)] == [
        "night", "early morning", "early afternoon", "early evening", "late evening"]
    now = datetime(2026, 11, 11, 20, 20).timestamp()
    assert day_words.day_label(now - 60, now) == "this evening at 20:19"
    assert day_words.day_label(now - 86400 * 3, now) == "on Sunday, 3 days ago, at 20:20"
    assert "yesterday" in day_words.day_label(now - 86400 * 1.2, now)


def test_the_seasons():
    assert [day_words.season_of(date(2026, month, 15)) for month in (1, 4, 7, 10, 12)] == [
        "winter", "spring", "summer", "autumn", "winter"]
    november = at(10)
    assert day_words.seasons("Buona estate a tutti!", november) == "Buon autunno a tutti!"
    assert day_words.seasons("happy spring", november) == "happy autumn"
    assert day_words.seasons("buon autunno e \"buona estate\"", november) == "buon autunno e \"buona estate\""
    assert day_words.seasons("buon inverno", datetime(2026, 11, 25, 10)) == "buon inverno"     # two weeks ahead
    assert day_words.seasons("questa estate calda", november) == "questa estate calda"
    assert day_words.off_season("Siamo in piena estate.", november) == "summer"
    assert day_words.off_season("It's already winter", november) == "winter"
    assert day_words.off_season("Sarebbe bello se fosse estate", november) == ""
    assert day_words.off_season("È autunno.", november) == ""


def test_fix_applies_every_rule():
    assert day_words.fix("Buonanotte! Buon venerdì!", at(8)) == "Buona giornata! Buon sabato!"
