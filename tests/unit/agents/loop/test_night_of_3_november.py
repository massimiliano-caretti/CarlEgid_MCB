"""The chat of the night of 3 November: a redo asked in Italian, a rewrite that came back as a scrap, a greeting of the
wrong part of the day."""

from __future__ import annotations

from datetime import datetime

from engine.agents.loop.echo_guard import asks_again, is_echo
from engine.agents.loop.final_rewrites import fragment
from engine.assistant.style.greetings import fix

TABLE = ("| Date | Sky | Min | Max |\n|---|---|---|---|\n| 2026-11-04 | Overcast, with considerable cloudiness | 11 | "
         "19.3 |\n| 2026-11-05 | Overcast and more clouds than sun | 10.5 | 19.6 |\n| 2026-11-06 | Slight rain in the "
         "afternoon | 10.5 | 14.7 |")


def test_the_same_answer_in_another_language_or_form_is_asked_for():
    for request in ("traducilo", "mettilo in una tabella", "più breve"):
        assert asks_again(request), request
    assert asks_again("in italiano per favore", TABLE)                # the table was in English
    assert not asks_again("parlami solo in italiano", "Resto pronta per il tuo prossimo comando, dimmi pure.")
    assert not asks_again("che tempo farà domani?")
    assert not is_echo(TABLE, TABLE, "in italiano per favore")


def test_a_rewrite_that_is_a_scrap_of_the_withdrawn_answer():
    withdrawn = ("Domani a Roma sarà coperto, minima 11 e massima 19 gradi, pioggia 0 mm con probabilità del 3 %; "
                 "giovedì qualche nuvola in più e venerdì pioggia al 23 %.")
    assert fragment("23 %", withdrawn) and fragment("", withdrawn)
    assert not fragment("Non lo so.", withdrawn)
    assert not fragment(withdrawn, withdrawn)


def test_a_greeting_of_the_wrong_part_of_the_day():
    night, morning, afternoon = datetime(2026, 11, 3, 23), datetime(2026, 11, 4, 8), datetime(2026, 11, 4, 15)
    assert fix("Buongiorno Max, sto bene.", night) == "Buonasera Max, sto bene."
    assert fix("buonasera! Dormito bene?", morning) == "buongiorno! Dormito bene?"
    assert fix("Good morning!", night) == "Good evening!"
    for text in ("Buonanotte, a domani.", 'Hai detto "buongiorno" a Paola.'):
        assert fix(text, night) == text
    assert fix("Buongiorno!", afternoon) == "Buongiorno!"


def test_a_table_to_a_question_about_her():
    from engine.agents.loop.personal_table import table_for_her

    table = "| Attività | Preferenza |\n|---|---|\n| Mare | Non verificata |\n| Montagna | Non verificata |"
    assert table_for_her(table, "dimmi un po ti piace andare al mare? e la montagna ti piace?")
    assert not table_for_her(table, "ti piace? mettilo in una tabella")
    assert not table_for_her(table, "che tempo farà domani a Roma?")
    assert not table_for_her("Adoro il mare, la montagna un po' meno.", "ti piace il mare?")


def test_a_greeting_answered_with_a_table_is_written_again():
    from engine.agents.loop.personal_table import table_for_her
    assert table_for_her(TABLE, "Buongiorno MainProfile")
    assert not table_for_her(TABLE, "Buongiorno, mi fai una tabella del meteo?")
