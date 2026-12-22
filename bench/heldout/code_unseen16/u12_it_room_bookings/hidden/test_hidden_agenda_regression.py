from datetime import date, datetime

import pytest

from prenotazioni import Agenda, Conflitto, PrenotazioneNonValida
from prenotazioni.intervalli import si_sovrappongono


def ora(h, m=0, giorno=2):
    return datetime(2026, 3, giorno, h, m)


def test_sovrapposizioni_vere():
    assert si_sovrappongono(ora(10), ora(11), ora(10, 30), ora(12))
    assert si_sovrappongono(ora(10), ora(12), ora(10, 30), ora(11))
    assert si_sovrappongono(ora(10), ora(11), ora(10), ora(11))
    assert not si_sovrappongono(ora(10), ora(11), ora(12), ora(13))


def test_conflitto_porta_le_prenotazioni():
    agenda = Agenda()
    prima = agenda.prenota("Blu", ora(10), ora(11), "acquisti")
    with pytest.raises(Conflitto) as errore:
        agenda.prenota("Blu", ora(10, 15), ora(10, 45), "vendite")
    assert errore.value.esistente is prima
    assert "acquisti" in str(errore.value)


def test_annulla_e_occupazione():
    agenda = Agenda()
    a = agenda.prenota("Blu", ora(9), ora(10))
    agenda.prenota("Blu", ora(10, 30), ora(11))
    agenda.prenota("Blu", ora(11, 15), ora(12))
    agenda.prenota("Blu", ora(13), ora(14))
    assert agenda.occupazione("Blu", date(2026, 3, 2)) == [(ora(9), ora(10)), (ora(10, 30), ora(11)),
                                                          (ora(11, 15), ora(12)), (ora(13), ora(14))]
    assert agenda.annulla(a.numero) and not agenda.annulla(a.numero)
    assert agenda.libera("Blu", ora(9), ora(10))


def test_durata_massima():
    with pytest.raises(PrenotazioneNonValida):
        Agenda().prenota("Blu", ora(6), ora(19))
