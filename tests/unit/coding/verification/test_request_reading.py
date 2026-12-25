"""
What a request asks to delete, rename or fix as a failing test (engine/coding/verification/request_reading.py), in both
directions. Audit 2026-12-25: "Remove app.py's global state" made the final check say "the request deletes app.py, but it
is still there", an example ("first_name diventa firstName") was read as a rename, and "test_slug.py fails" asked for
ever for a test called test_slug.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from engine.coding.verification import request_checks as rc
from engine.coding.verification.evidence import EvidenceLog, RunRecord
from engine.coding.verification.request_reading import deleted_paths, named_tests, rename_pairs
from engine.coding.verification.shell_test_runs import shell_status


# --------------------------------------------------------------------------- #
# Deletes: the path is the whole object of a verb the person asks
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, paths", [
    ("Delete legacy.py", ["legacy.py"]),
    ("Delete the old utils.py file.", ["utils.py"]),
    ("Split it into a package. Then delete utils.py and update every import", ["utils.py"]),
    ("Please remove `core/old_api.py` from the repository", ["core/old_api.py"]),
    ("Delete a.py, b.py and pkg/c.py", ["a.py", "b.py", "pkg/c.py"]),
    ("Delete a.py and b.py must import c", ["a.py"]),
    ("Can you delete legacy.py?", ["legacy.py"]),
    ("We need to remove helpers.py because nobody imports it", ["helpers.py"]),
    ("- move the constants\n- delete settings.ini;\n- update the README", ["settings.ini"]),
    ("Rimuovi il file vecchio.py dal progetto e aggiorna gli import", ["vecchio.py"]),
    ("Elimina utils.py, non serve più", ["utils.py"]),
    ("Sposta le funzioni, poi cancella utils.py", ["utils.py"]),
    ("Puoi eliminare main_old.py?", ["main_old.py"]),
    ("Nel pacchetto crm elimina crm/old.py", ["crm/old.py"]),
])
def test_files_to_delete(text, paths):
    assert deleted_paths(text) == paths


@pytest.mark.parametrize("text", [
    "Remove app.py's global state",
    "Remove `app.py`'s global state",
    "Remove the global state from app.py",
    "Remove utils.py dependency from main.py",
    "Delete legacy.py imports from core/__init__.py",
    "Remove main.py and utils.py imports",
    "Remove config.json from the list of files loader.py reads",
    "Rimuovi config.json dalla lista dei file letti in loader.py",
    "Rimuovi config.json, data.json dalla lista dei file letti",
    "Elimina utils.py come dipendenza di main.py",
    "Rimuovi i\nfile config.json\ndalla lista",
    "Do not delete legacy.py, fix the bug",
    "Don't move or delete legacy.py",
    "Non cancellare a.py",
    "Sistema il modulo senza eliminare a.py",
    "Delete utils.py if nobody uses it",
    "Add a button to delete cache.db",
    "Aggiungi un comando per cancellare cache.db",
    "The cleanup job must delete temp.json when the process ends",
    "Delete temp.json after each run",
    "Print the message \"please delete utils.py\" at the end",
    "In the docs explain how to delete old.py",
    "```\ndelete utils.py\n```\nis what the log says",
])
def test_requests_that_delete_no_file(text):
    assert deleted_paths(text) == []


# --------------------------------------------------------------------------- #
# Renames: asked with a verb, or the whole request
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, pairs", [
    ("Rename Customer to Client everywhere", [("Customer", "Client")]),
    ("We need to rename Customer to Client", [("Customer", "Client")]),
    ("Vorrei rinominare Customer in Client", [("Customer", "Client")]),
    ("Rename these:\n- load_a -> fetch_a\n- load_b -> fetch_b", [("load_a", "fetch_a"), ("load_b", "fetch_b")]),
    ("Rename: load_a -> fetch_a, load_b -> fetch_b", [("load_a", "fetch_a"), ("load_b", "fetch_b")]),
    ("Rinomina Customer in Client; il metodo load_customers diventa load_clients",
     [("Customer", "Client"), ("load_customers", "load_clients")]),
    ("`get_user` diventa `fetch_user`", [("get_user", "fetch_user")]),
    ("La funzione load_users diventa load_people ovunque", [("load_users", "load_people")]),
    ("Customer -> Client", [("Customer", "Client")]),
])
def test_renames(text, pairs):
    assert rename_pairs(text) == pairs


@pytest.mark.parametrize("text", [
    "Aggiungi to_camel: first_name diventa firstName",
    "Aggiungi to_camel. first_name diventa firstName.",
    "Write snake_to_camel: `hello_world` -> `helloWorld`",
    "Convert keys: user_id -> userId in the JSON output",
    "Add these conversions:\n- user_id -> userId\n- last_name -> lastName",
    "Rename the helper to to_snake and add an example: firstName -> first_name",
    "Don't rename Customer to Client",
    "Non rinominare Customer in Client, correggi il bug",
    "Add a command to rename old_name to new_name",
    "The crash started after renaming load_a to load_b",
    "The order goes Draft_x -> Published_y when it is approved",
    "Ora user_id diventa userId nel JSON, è un errore",
    "move on to the next step",
])
def test_requests_that_rename_nothing(text):
    assert rename_pairs(text) == []


# --------------------------------------------------------------------------- #
# Failing tests: a file is satisfied by a run of that file
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, names", [
    ("test_slug.py fails: fix slugify so accented titles work", ["test_slug.py"]),
    ("The tests in tests/test_money.py fail. Fix money.py.", ["tests/test_money.py"]),
    ("Il test test_cart.py fallisce, correggi il carrello", ["test_cart.py"]),
    ("cart.test.js is failing", ["cart.test.js"]),
    ("test_slug.py fails, fix it and add a test in test_words.py", ["test_slug.py"]),
    ("il test test_due_on_sunday fallisce", ["test_due_on_sunday"]),
    ("tests/test_slug.py::test_accents fails", ["tests/test_slug.py::test_accents"]),
    ("Fix the errors in parser.py and add a test in test_parser.py", []),
    ("Correggi gli errori di parser.py e aggiungi un test in test_parser.py", []),
    ("All tests in test_api.py must keep passing, return error 503 when the db is down", []),
    ("Load the fixture test_data.json, it fails now", []),
])
def test_failing_tests_named(text, names):
    assert named_tests(text) == names


def finding(status, name="test_slug.py", root="."):
    return rc.run_checks(root, [rc.RequestCheck(rc.NAMED_TEST, name)], status=status)[0]


def test_a_test_file_is_satisfied_by_its_tests():
    green = {"tests/test_slug.py::test_accents": "passed", "tests/test_slug.py::test_basic": "passed"}
    assert finding(green).ok is True and finding(green, "tests/test_slug.py").ok is True
    red = finding(green | {"tests/test_slug.py::test_basic": "failed"})
    assert red.ok is False and "still fails" in red.finding
    other = finding({"tests/test_other_slug.py::test_a": "passed"})
    assert other.ok is None and "has not run" in other.finding


def shell(command: str, code: int = 0, **counts) -> RunRecord:
    return RunRecord(kind="test", source="shell", command=command, exit_code=code, counts=counts or {"passed": 3})


@pytest.mark.parametrize("command, name, ok", [
    ("pytest tests/test_slug.py -q", "test_slug.py", True),
    ("python -m pytest ./tests/test_slug.py", "tests/test_slug.py::test_accents", True),
    ("pytest tests/test_slug.py::test_accents", "tests/test_slug.py::test_accents", True),
    ("pytest -q", "tests/test_slug.py::test_accents", True),
    ("pytest tests/", "tests/test_slug.py", True),
    ("pytest tests/test_other.py", "tests/test_slug.py", None),
    ("pytest -q -k accents", "tests/test_slug.py", None),               # a filtered run may have skipped it
    ("cd packages/a && pytest -q", "tests/test_slug.py", None),         # the suite of another folder
])
def test_a_green_shell_run_counts_for_the_tests_it_selected(command, name, ok):
    assert finding(shell_status([shell(command)]), name).ok is ok


def test_a_red_or_empty_shell_run():
    assert finding(shell_status([shell("pytest tests/test_slug.py", 1, passed=1, failed=1)])).ok is False
    assert finding(shell_status([shell("pytest -q", 1, passed=1, failed=1)])).ok is None      # which one failed?
    assert shell_status([shell("pytest -q", 0, passed=0)]) == {}


def test_the_evidence_of_a_turn_includes_the_models_shell_runs(tmp_path):
    evidence = EvidenceLog()
    evidence.record(shell("pytest tests/test_slug.py"))
    loop = SimpleNamespace(verification=SimpleNamespace(root=str(tmp_path), evidence=evidence))
    assert finding(rc.test_status(loop, tmp_path)).ok is True
    evidence.generation = 1                              # an edit after the run: it proves nothing any more
    assert finding(rc.test_status(loop, tmp_path)).ok is None


@pytest.mark.parametrize("piece", ["delete a.py, ", "rename A_b to B_c ", "A_b -> B_c, ", "test_x.py fails ", "remove the ",
                                   "delete ", " in the a ", "a_b diventa ", "`x` \"y\" ", "a/", "a.", "\n- x_y -> y_x"])
def test_reading_a_long_request_is_linear(piece):
    text = piece * (50_000 // len(piece))
    started = time.perf_counter()
    rc.checks_from_request(text)
    assert time.perf_counter() - started < 3
