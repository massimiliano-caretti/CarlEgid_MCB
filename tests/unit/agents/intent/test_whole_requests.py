"""
Whole requests, read as a coding turn reads them: what may change, whether a change is asked, whether it is a bug, and
which deterministic checks follow. Written apart from the readers' own examples (2026-12-25).
"""

from __future__ import annotations

import pytest

from engine.agents.intent.detectors import action_of, read_only_of
from engine.agents.modes.debug_mode.detection import is_bug_task
from engine.coding.verification.request_checks import checks_from_request

# request, read-only, a change is asked, a bug (None: not asserted)
REQUESTS = [
    ("Analizza il modulo pagamenti e dimmi cosa non va, senza modificare nulla", 1, 0, None),
    ("Dimmi perché il test fallisce e sistemalo", 0, 1, 1),
    ("Spiega come funziona parser.py", None, 0, 0),
    ("Come mai la data è sbagliata? Mettila a posto", 0, 1, None),
    ("Leggi il codice e correggi gli errori che trovi", 0, 1, None),
    ("Non toccare i test, ma fai passare la suite", 0, 1, None),
    ("Only review the diff, do not edit anything", 1, 0, 0),
    ("Could you explain the retry logic?", None, 0, 0),
    ("Can you make the parser accept tabs?", 0, 1, 0),
    ("The sidebar should collapse on mobile", 0, 1, 0),
    ("Il campo email deve essere obbligatorio", 0, 1, 0),
    ("I need a CLI that converts csv to json", 0, 1, 0),
    ("Mi serve sapere quali file usano requests", None, 0, 0),
    ("What should I do to run the tests?", None, 0, 0),
    ("Should we use postgres or sqlite?", None, 0, 0),
    ("Add an error page for 404", 0, 1, 0),
    ("Implement crash reporting", 0, 1, 0),
    ("The export crashes with an empty list", 0, None, 1),
    ("L'app si blocca quando apro un file grande", 0, None, 1),
    ("Aggiungi la gestione degli errori al client HTTP", 0, 1, 0),
    ("Refactor utils.py into smaller modules", 0, 1, 0),
    ("Rimuovi il codice morto da utils.py", 0, 1, 0),
    ("Non serve cambiare il database, cambia solo la query", 0, 1, 0),
    ("Correggi il bug e poi spiegami cosa hai fatto", 0, 1, 1),
    ("Prima di scrivere codice fammi vedere il piano e aspetta il mio ok", None, None, 0),
    ("Make it faster", 0, 1, 0),
    ("Is it possible that the cache is stale? If so, fix it", 0, 1, None),
    ("Rename the class Foo to Bar everywhere", 0, 1, 0),
    ("Make the tests pass", 0, 1, None), ("Get all tests to pass without touching them", 0, 1, None),
    ("Fai funzionare il login", 0, 1, None), ("Come faccio a far passare i test?", None, 0, None),
    ("Do the tests pass?", None, 0, None), ("Spiegami come fai passare i test", None, 0, None),
    ("How do you make the tests pass?", None, 0, None), ("Mettila giù semplice: cosa fa parser.py?", None, 0, None),
]
# request, the deletes / renames / moves the final gate then checks
CHECKED = [
    ("Delete the unused function from old.py", []), ("Remove old.py", ["delete"]), ("Elimina il file legacy/old.py", ["delete"]),
    ("Remove the dependency on config.json in app.py", []), ("Togli da main.py la stampa di debug", []),
    ("Delete old.py and its tests", ["delete"]), ("Rimuovi vecchio.py e aggiorna gli import", ["delete"]),
    ("Do not delete old.py", []), ("Rename get_user to fetch_user", ["rename"]),
    ("The output maps a -> b, keep it", []), ("Convert snake_case keys: user_id -> userId in the JSON output", []),
    ("Sposta helpers.py in utils/helpers.py", ["move"]), ("Remove trailing spaces from data.csv", []),
    ("Se old.py non serve più, dimmelo", []), ("cancella i file temporanei creati da build.py", []),
]


@pytest.mark.parametrize("text, read_only, change, bug", REQUESTS)
def test_a_request_is_read_as_it_is_meant(text, read_only, change, bug):
    if read_only is not None:
        assert read_only_of(text) == bool(read_only)
    if change is not None:
        assert (action_of(text, coding=True) in ("modify", "create")) == bool(change)
    if bug is not None:
        assert is_bug_task(text) == bool(bug)


@pytest.mark.parametrize("text, wanted", CHECKED)
def test_only_what_is_asked_is_checked(text, wanted):
    kinds = {check.kind for check in checks_from_request(text)}
    assert sorted(kinds & {"delete", "rename", "move", "move_symbol"}) == wanted
