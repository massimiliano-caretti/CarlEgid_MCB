"""
Protections stated in the request become globs the turn's write tools refuse (engine/coding/workspace/
request_protections.py, read by protected_paths.write_problem). Bench 2026-12-12: "non toccare i test" (v2/12) and
"Do not change the tests in test/" (v2/19) were only checked at the end, and the model wrote new tests there.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.coding.workspace.protected_paths import write_problem
from engine.coding.workspace.request_protections import (TESTS, covers_tests, forbids_test_edits, globs_from_request,
                                                         match, write_refusal)

TASK_12 = ("Il test tests/test_recurrence.py::test_monthly_end_of_month fallisce. Il test è giusto: un evento\n"
           "mensile fissato il 31 deve cadere il 31 nei mesi che lo hanno. Correggi il codice in planner/, non "
           "toccare i test.")
TASK_19 = ("Find where the discount is applied and fix it so every code is applied exactly once. Do not change the "
           "tests in\ntest/ (they describe the expected behaviour) and keep the exported functions' names.")
TASK_07 = ("Nel pacchetto crm rinomina la classe Customer in Client ovunque (codice, test, README) e sposta il\n"
           "modulo crm/customer.py in crm/client.py.")


@pytest.mark.parametrize("text", [
    TASK_12, TASK_19, "don't modify the tests", "Lascia stare i test come sono e sistema parse()",
    "i test non vanno modificati", "senza modificare i test esistenti", "Ne modifie pas les tests",
    "No modifiques los tests", "Bitte die Tests nicht ändern", "the tests must not be changed"])
def test_a_prohibition_on_the_tests_in_any_language(text):
    assert forbids_test_edits(text)
    assert covers_tests(globs_from_request(text))


@pytest.mark.parametrize("text", [
    TASK_07, "Update the tests to the new API", "Add a test for parse() and fix it", "Migra il pacchetto tracker",
    "non toccare config.py ma aggiorna i test"])
def test_no_prohibition_on_the_tests(text):
    assert not forbids_test_edits(text)


def test_named_files_and_folders_are_read_from_the_prohibition_clause_only():
    assert globs_from_request("Fix a.py without changing b.py") == ("b.py",)
    assert globs_from_request("Without changing b.py, fix a.py") == ("b.py",)
    assert globs_from_request("Do not touch src/legacy/, the rest is yours") == ("src/legacy/*",)
    assert globs_from_request("Correggi la funzione senza modificare config/settings.yaml né i test") == (
        TESTS, "config/settings.yaml")
    assert globs_from_request(TASK_19) == (TESTS, "test/*")
    assert globs_from_request("Fix the bug in parser.py") == ()


def test_match_covers_test_files_and_tests_folders():
    globs = (TESTS, "test/*")
    for path in ("test/pricing.test.mjs", "tests/test_repro.py", "test_x.py", "pkg/tests/a.py", "conftest.py"):
        assert match(path, globs), path
    for path in ("src/cart.js", "planner/dates.py", "src/testing_utils.py"):
        assert match(path, globs) == "", path
    assert match("src/legacy/a.py", ("src/legacy/*",)) == "src/legacy/*"


def test_write_problem_refuses_a_protected_path_of_the_project(tmp_path):
    context = SimpleNamespace(project_root=tmp_path, workspace=tmp_path / "ws", extra_roots=(), services=None,
                              request_protected=(TESTS,))
    refusal = write_problem(tmp_path / "tests" / "test_new.py", context)
    assert refusal and "REFUSED" in refusal and "tests/test_new.py" in refusal
    assert write_problem(tmp_path / "planner" / "dates.py", context) is None
    assert write_refusal(tmp_path.parent / "elsewhere" / "test_x.py", context) is None     # outside the project
    context.request_protected = ()
    assert write_problem(tmp_path / "tests" / "test_new.py", context) is None             # nothing protected


def test_write_file_tool_refuses_a_test_the_request_protects(services, tmp_path):
    from engine.tools.files.files import WriteFileTool
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                          project_root=tmp_path)
    context.request_protected = globs_from_request(TASK_12)
    refused = asyncio.run(WriteFileTool().run({"path": "tests/test_repro.py", "content": "x = 1\n"}, context))
    assert not refused.ok and "REFUSED" in refused.output
    assert not (tmp_path / "tests" / "test_repro.py").exists()
    written = asyncio.run(WriteFileTool().run({"path": "planner/fix.py", "content": "x = 1\n"}, context))
    assert written.ok and (tmp_path / "planner" / "fix.py").is_file()


def test_a_folder_at_the_end_of_a_sentence_is_protected():
    """v2/14: "Non modificare src/." protected nothing, the full stop hid the folder."""
    assert globs_from_request("I test devono passare con il codice attuale. Non modificare src/.") == ("src/*",)
    assert match("src/validate.js", globs_from_request("Do not touch src/.")) == "src/*"


def test_what_the_request_allows_is_never_refused():
    """A prohibition names what it allows after its exception word: the write tools refused exactly those files."""
    for text in ("Do not change anything outside src/api/ please", "Do not edit any file except src/a.py.",
                 "Non modificare nulla fuori da src/", "Do not touch files other than src/a.py",
                 "Do not change any other file in src/", "Do not touch src/ except src/a.py"):
        assert globs_from_request(text) == (), text
    assert globs_from_request("Do not touch lib/ except src/a.py") == ("lib/*",)
