"""A redo asked in another language, a rewrite that came back as a scrap, a greeting of the wrong part of the day."""

from __future__ import annotations

from datetime import datetime

from engine.agents.loop.echo_guard import asks_again, is_echo
from engine.agents.loop.final_rewrites import fragment
from engine.assistant.style.greetings import fix

TABLE = ("| Day | Room | Open | Close |\n|---|---|---|---|\n| 2026-03-02 | Reading room, with the large tables | 9 | "
         "18.5 |\n| 2026-03-03 | Map room and the small garden | 10.5 | 17.5 |\n| 2026-03-04 | Toy room in the "
         "morning | 9.5 | 12.5 |")


def test_the_same_answer_in_another_language_or_form_is_asked_for():
    for request in ("traducilo", "mettilo in una tabella", "più breve"):
        assert asks_again(request), request
    assert asks_again("in italiano per favore", TABLE)                # the table was in English
    assert not asks_again("rispondi solo in italiano", "Va bene, la scheda del libro è pronta: dimmi pure.")
    assert not asks_again("a che ora apre la sala mappe?")
    assert not is_echo(TABLE, TABLE, "in italiano per favore")


def test_a_rewrite_that_is_a_scrap_of_the_withdrawn_answer():
    withdrawn = ("Il museo di Siena apre alle 9 e chiude alle 18, biglietto 4 euro con uno sconto del 5 % per i soci; "
                 "sabato qualche sala in più e domenica sconto al 35 %.")
    assert fragment("35 %", withdrawn) and fragment("", withdrawn)
    assert not fragment("Non lo so.", withdrawn)
    assert not fragment(withdrawn, withdrawn)


def test_a_greeting_of_the_wrong_part_of_the_day():
    night, morning, afternoon = datetime(2026, 3, 10, 23), datetime(2026, 3, 11, 8), datetime(2026, 3, 11, 15)
    assert fix("Buongiorno Paolo, tutto pronto.", night) == "Buonasera Paolo, tutto pronto."
    assert fix("buonasera! Il pane è pronto?", morning) == "buongiorno! Il pane è pronto?"
    assert fix("Good morning!", night) == "Good evening!"
    for text in ("Buonanotte, a domani.", 'Hai detto "buongiorno" ad Anna.'):
        assert fix(text, night) == text
    assert fix("Buongiorno!", afternoon) == "Buongiorno!"
