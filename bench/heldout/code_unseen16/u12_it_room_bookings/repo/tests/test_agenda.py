from datetime import date, datetime

import pytest

from prenotazioni import Agenda, Conflitto, PrenotazioneNonValida
from prenotazioni.formato import stampa_giorno


def ora(h, m=0, giorno=2):
    return datetime(2026, 3, giorno, h, m)


def test_prenota_e_conflitto():
    agenda = Agenda()
    agenda.prenota("Blu", ora(10), ora(11), "acquisti")
    with pytest.raises(Conflitto):
        agenda.prenota("Blu", ora(10, 30), ora(12))
    agenda.prenota("Rossa", ora(10, 30), ora(12))


def test_orari_non_validi():
    with pytest.raises(PrenotazioneNonValida):
        Agenda().prenota("Blu", ora(11), ora(10))


def test_stampa():
    agenda = Agenda()
    agenda.prenota("Blu", ora(9), ora(9, 30), "standup")
    assert stampa_giorno(agenda, "Blu", date(2026, 3, 2)) == "Blu - 02/03/2026\n  09:00-09:30  standup"
