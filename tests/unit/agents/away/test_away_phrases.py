"""
The away detector (engine/agents/away/phrases.py): "I'm away, go on" in several languages switches the mode; the
same words about the work ("vado via dal file", "the error goes away"), quoted or inside code, do not.
"""

from __future__ import annotations

import time

import pytest

from engine.agents.away.phrases import says_away

AWAY = [
    "non sono davanti al computer, fai tu il refactoring",
    "vado via, procedi",
    "le domande me le fai dopo",
    "Vado via dal computer: continua tu",
    "devo scappare, vai avanti tu con i test",
    "torno tra un'ora, procedi pure",
    "sarò via tutto il pomeriggio",
    "I'm away, go on",
    "I'm not at my desk, finish the report",
    "ask me later, finish the report",
    "I have to go, carry on with the migration",
    "Save your questions for when I'm back",
    "AFK for an hour",
    "brb, keep going",
    "je ne suis pas devant l'ordinateur",
    "je pars, continue",
    "me voy, sigue con el informe",
    "ich bin nicht am Computer",
    "ich muss los, mach weiter",
    "não estou em frente ao computador",
    "vou sair, continua",
    "я ухожу, продолжай",
    "我不在电脑前",
    "質問は後で",
]

NOT_AWAY = [
    "vado via dal file e procedi con il test",
    "procedi con il refactoring",
    "se hai domande dopo aver letto, chiedi",
    "fai una lista di domande per dopo",
    "esco dal ciclo e continua",
    "devo andare a capo? continua",
    "the error goes away, continue",
    "I'm leaving the test as it is, continue",
    "I need to go through the logs and continue",
    "I need to run the tests and continue",
    "add a save for later button",
    "away team stats",
    "continua",
    "",
    "```\nI'm away, go on\n```",
    "> vado via, procedi\nche ne pensi di questo messaggio?",
    "leggi `vado via, procedi` nel file",
]


@pytest.mark.parametrize("text", AWAY)
def test_away_phrases_in_several_languages(text):
    assert says_away(text), text


@pytest.mark.parametrize("text", NOT_AWAY)
def test_the_same_words_about_the_work_are_no_departure(text):
    assert not says_away(text), text


def test_a_long_message_is_read_at_its_edges():
    long_log = "riga di log qualsiasi\n" * 400
    assert says_away("vado via, procedi\n" + long_log)
    assert not says_away(long_log[:800] + "vado via, procedi" + long_log[:800] * 3)   # the middle is not read


def test_the_check_costs_microseconds():
    text = "Puoi sistemare la funzione parse_date nel file utils.py e aggiungere i test?"
    says_away(text)                                       # the expressions are compiled at the first call
    started = time.perf_counter()
    for _ in range(1000):
        says_away(text)
    assert (time.perf_counter() - started) / 1000 < 0.002   # ~30 µs measured; generous for a loaded machine
