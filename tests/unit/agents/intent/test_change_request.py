"""
A change asked next to an explanation is a change (engine/agents/intent/change_request.py, detectors.read_only_of): a
request read as read-only has every write tool refused, so "Perché il totale è 0? Correggilo" could not be done.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from engine.agents.intent import change_request, detectors as D
from engine.agents.modes.intent_enforcement import read_only_turn
from engine.coding.turn.work_question import is_work_question


@pytest.mark.parametrize("text", [
    "Perché il totale è 0? Correggilo",
    "Spiegami perché il totale è 0 e sistemalo",
    "Just tell me when done. Add a cache to store.py",
    "Why is the total 0? Can you fix it?",
    "Perché il totale è 0? Puoi sistemarlo?",
    "Perché la lista è vuota? Risolvi.",
    "Dimmi solo quando hai finito, aggiungi la cache a store.py",
    "Prima proponi, poi implementa la cache in store.py",
    "First propose a design, then implement it",
    "Before changing anything, read the docs. Then fix the crash in loader.py",
    "Update the README without touching the code",
    "Scrivi i test di orders.py senza toccare il codice",
    "Spiegami cosa non va nel parser, poi risolvilo",
    "Cosa fa questa funzione? Rinominala in total_price",
    "Come funziona il retry? Rendilo configurabile",
    "Explain why it is slow. Simplify the loop.",
    "Just tell me what is wrong and fix it",
    "Dimmi solo cosa c'è che non va e correggilo",
    "Perché il totale è 0, correggilo per favore",
    "How does the cache work? Please disable it in tests",
    "Why does load() fail on empty files? Handle them.",
])
def test_an_ordered_change_is_never_read_only(text):
    assert not D.read_only_of(text)
    settings = SimpleNamespace(agent=SimpleNamespace(intent_contract=True))
    assert not read_only_turn(settings, text, plan_turn=False, plan_approved=False, has_tools=True)


@pytest.mark.parametrize("text", [
    "Spiegami come correggerlo",
    "Spiegami perché dovrei correggerlo",
    "Propose a fix first",
    "Proponi prima una soluzione, poi vediamo",
    "Prima proponi, poi implementa dopo la mia conferma",
    "First propose, then implement it once I approve",
    "Proponi prima un piano; implementalo solo quando ti do l'ok",
    "Just tell me how to add and remove a column",
    "Just tell me how to find it and fix it",
    "Just tell me why it fails",
    "Don't change anything, just tell me why parse() is slow. Then we fix it",
    "Non modificare nulla. Spiegami il parser",
    "Non toccare il codice, spiegami il bug",
    "Don't touch the code, explain the README",
    "Perché il totale è 0?",
    "Perché il totale è 0? Scrivimi un riassunto",
    "Just tell me what it does. Write a short summary.",
    "Dimmi solo cosa fa. Scrivi un elenco.",
    'Come funziona "correggilo"?',
    "Spiegami in generale come funziona",
    "Cosa fa il metodo e in quale file si trova?",
    "Just tell me: is it safe? Should I remove it?",
    "Spiegami perché il job legge il file e lo chiude",
    "Spiegami la ricorsione e rendila semplice",
])
def test_an_explanation_or_a_proposal_alone_stays_read_only(text):
    assert D.read_only_of(text)


@pytest.mark.parametrize("text, kind", [
    ("Fix the parser", D.MODIFY), ("Could you please also add a cache?", D.MODIFY),
    ("Create a config loader", D.CREATE), ("Il test è rosso: sistemalo", D.MODIFY), ("Puoi implementarlo?", D.MODIFY),
    ("- rimuovi il vecchio endpoint", D.MODIFY), ("Risolvi il problema", D.MODIFY), ("Extract a helper", D.MODIFY),
    ("Fix or rewrite?", ""), ("Dovrei aggiungere un indice?", ""), ("Don't fix it", ""), ("Non correggerlo", ""),
    ("Update: it works now", ""), ("Build fails on CI", ""), ("La modifica del file è lenta", ""), ("In generale va bene", ""),
    ("The button says \"delete it\"", ""), ("Write me a short summary", ""), ("Scrivi un riassunto", ""),
    ("How to add and remove a column", ""), ("Port 8080 is busy", ""), ("Make sure you understand it", ""), ("", ""),
])
def test_what_counts_as_an_order(text, kind):
    assert change_request.asked_change(text) == kind


def test_a_question_about_the_work_that_ends_in_an_order_is_a_task():
    assert not is_work_question("Perché hai messo 0? Correggilo")
    assert is_work_question("Perché hai cambiato il totale?") and is_work_question("Quali file hai modificato?")


@pytest.mark.parametrize("unit", ["please ", "and ", ", ", "fix it and ", "((((", "come ", "how to ", "then, then ", "a",
                                  "if i ", "senza ", "- ", "make a ", "\n"])
def test_long_requests_are_read_in_linear_time(unit):
    text = unit * (50000 // len(unit))
    started = time.process_time()                          # CPU time: the wait for a busy machine does not count
    change_request.asked_change(text)
    D.read_only_of(text)
    assert time.process_time() - started < 3.0
