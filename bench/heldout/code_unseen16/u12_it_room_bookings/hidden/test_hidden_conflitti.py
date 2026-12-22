from datetime import datetime

import pytest

from prenotazioni import Agenda, Conflitto


def ora(h, m=0, giorno=2):
    return datetime(2026, 3, giorno, h, m)


def test_consecutive_accettate():
    agenda = Agenda()
    agenda.prenota("Blu", ora(10), ora(11), "a")
    agenda.prenota("Blu", ora(11), ora(12), "b")
    agenda.prenota("Blu", ora(9), ora(10), "c")
    assert [p.chi for p in agenda.di_sala("Blu")] == ["c", "a", "b"]
    assert agenda.libera("Blu", ora(12), ora(13))
    assert agenda.libera("Blu", ora(8), ora(9))


def test_notte_a_cavallo_della_mezzanotte():
    agenda = Agenda()
    agenda.prenota("Server", ora(22), ora(2, giorno=3), "backup")
    with pytest.raises(Conflitto):
        agenda.prenota("Server", ora(1, giorno=3), ora(3, giorno=3))
    assert not agenda.libera("Server", ora(1, 30, giorno=3), ora(4, giorno=3))
    assert agenda.libera("Server", ora(2, giorno=3), ora(4, giorno=3))
    agenda.prenota("Server", ora(2, giorno=3), ora(5, giorno=3), "manutenzione")


def test_prenotazione_lunga_che_contiene_un_altra():
    agenda = Agenda()
    agenda.prenota("Verde", ora(10), ora(10, 30))
    with pytest.raises(Conflitto):
        agenda.prenota("Verde", ora(9), ora(12))
    agenda.prenota("Verde", ora(6, giorno=3), ora(7, giorno=3), "pulizie")
    with pytest.raises(Conflitto):
        agenda.prenota("Verde", ora(20), ora(6, 30, giorno=3))
    agenda.prenota("Verde", ora(20), ora(6, giorno=3))
