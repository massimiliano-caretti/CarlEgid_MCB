"""
A bug told in plain words is a bug task, an error a new function must raise is not
(engine/coding/turn/malfunction.py, engine/agents/modes/debug_mode/feature_words.py).
"""

from __future__ import annotations

import time

import pytest

from engine.agents.modes.debug_mode import is_bug_task


@pytest.mark.parametrize("text", [
    "Il totale delle fatture è sbagliato",
    "Users see duplicated rows",
    "The app hangs when the list is empty",
    "L'export CSV perde l'ultima riga",
    "The total is off by one cent on some invoices",
    "Il calcolo dell'IVA non torna",
    "Gli utenti vedono righe doppie dopo il refresh",
    "Trova il problema e correggilo",
    "sorting is wrong for negative numbers",
    "The app hangs when I close the window",
    "Quando salvo il file l'app si blocca",
    "Quando chiudo la finestra l'app resta bloccata",
    "When I press save the window freezes",
    "Why is the total wrong? Fix it",
    "Perché il totale è sbagliato? Correggilo",
    "Add a fix for the crash",
    "Add a check because load() raises KeyError on empty files",
    "Fix the bug: anything else raises ValueError but it should return None",
    "Fix the off by one in pager.py",
    "The confirmation email is sent twice",
    "La mail di conferma viene inviata due volte",
    "The report shows the wrong month",
    "Some rows are missing from the export",
    "The save button doesn't save the notes",
    "Il pulsante non salva le note",
    "The parser silently drops comments",
    "La dashboard non si aggiorna",
    "There's a memory leak in cache.py",
    "Add a regression test for the crash in load()",
    "Fix the error handling in client.py",
    "Fix the error page: it is broken",
    "Add the missing import, the tests are failing",
    "save() throws a TypeError on empty input. Add a test.",
    "C'è un problema con le date",
    "I messaggi vengono mostrati due volte",
    "Gli sconti sono sbagliati se il carrello è vuoto",
    "Rename the class Bug to Issue: the build is broken",
])
def test_a_reported_malfunction_is_a_bug_task(text):
    assert is_bug_task(text) is True


@pytest.mark.parametrize("text", [
    "Add divide(a,b) that raises ZeroDivisionError when b is 0",
    "Aggiungi la gestione degli errori",
    "Rename the class Bug to Issue",
    "Implement parse_config; it raises a ConfigError on missing keys",
    "Implementa il login; se la password è sbagliata mostra un errore",
    "Aggiungi la validazione: se l'email non è valida solleva ValueError",
    "Aggiungi la validazione. Se l'email manca, mostra un errore",
    "Add validation: withdraw raises InsufficientFunds error if balance is too low",
    "La pagina di errore 404 deve avere un pulsante Home",
    "Create a crash reporter module",
    "Add a bug tracker model with title and status",
    "Refactor the failing-over logic without changing behaviour",
    "Write tests for the error handling of parser.py",
    "Scrivi i test per i casi in cui parse fallisce",
    "Add a retry when the request fails",
    "If the total is wrong, show a warning",
    "Se il totale è sbagliato mostra un avviso",
    "Quando il totale è sbagliato mostra un avviso",
    "Mark the rows that are wrong in red",
    "Evidenzia le righe che sono sbagliate",
    "The total should never be wrong",
    "The README is wrong about the port, update it",
    "Freeze the dependencies in requirements.txt",
    "Rimuovi le righe duplicate da users.csv",
    "Remove duplicated rows from users.csv",
    "The code is duplicated in a.py and b.py: extract a helper",
    "Is the total wrong?",
    "Il totale non è sbagliato, ma vorrei due decimali",
    'Write "Something is wrong" in the header',
    'Add a label "the app hangs" to the FAQ',
    "Users can freeze their account",
    "We don't run the tests on Windows, add a CI job",
    "Mostra le righe sbagliate in rosso",
    "Rinomina la tabella bug in segnalazioni",
    "Support retries: if the upload fails, try again",
    "Create an enum Crash with three values",
    "Sort the orders by date",
    "The function returns the number of duplicated rows",
    "The player loses a life when hit",
    "Il gioco finisce quando il giocatore perde",
    "Cosa fa la funzione total?",
    "Add dark mode",
    "Dimmi perché il totale è sbagliato",
    "Explain why the total is wrong",
    "Check if users see duplicated rows",
    'Aggiungi "Il totale è sbagliato" ai messaggi',
])
def test_a_feature_a_name_or_a_condition_is_not(text):
    assert is_bug_task(text) is False


@pytest.mark.parametrize("unit", ["rows ", "is ", "the app hangs ", "when ", "add ", "raise ", "rename a ", "righe sono ",
                                  "a", "if that ", "\n", "class Bug ", "non ", "row is, ", "that that "])
def test_long_requests_are_read_in_linear_time(unit):
    text = unit * (50000 // len(unit))
    started = time.perf_counter()
    is_bug_task(text)
    assert time.perf_counter() - started < 3.0
