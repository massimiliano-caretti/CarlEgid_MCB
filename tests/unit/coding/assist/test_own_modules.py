"""A module of the project that does not import is not a library to install (engine/coding/assist/own_modules.py)."""

import os
import subprocess

import pytest

from engine.coding.assist import own_modules as own
from engine.coding.assist.next_step import LoopFacts, advise
from engine.coding.strategies import procedure_gates
from engine.coding.verification.classification import classified_details
from engine.coding.verification.integrity_facts import file_facts
from engine.coding.verification.integrity_guard import compare

SPLIT = "Split utils.py into a package:\n- textkit/strings.py with slugify\n- textkit/__init__.py\nThen delete utils.py."
MISSING = 'Traceback:\n  File "blog/posts.py", line 1, in <module>\nModuleNotFoundError: No module named \'{}\''


@pytest.fixture
def project(tmp_path):
    for path, text in {"utils.py": "def slugify(t): return t\n", "blog/__init__.py": "",
                       "blog/posts.py": "from utils import slugify\n", "backend/shop/__init__.py": "",
                       "tests/redis/test_store.py": "import redis\n"}.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text)
    env = {**os.environ, "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@b", "GIT_COMMITTER_NAME": "a",
           "GIT_COMMITTER_EMAIL": "a@b"}
    for command in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "x"]):
        subprocess.run(["git", "-c", "commit.gpgsign=false", *command], cwd=tmp_path, check=True, env=env)
    return tmp_path


def test_the_files_a_text_names():
    assert own.named_paths("see https://x.org/psf/requests/ and textkit/strings.py, ./store.py or models/ (and/or)") == [
        "textkit/strings.py", "store.py", "models/"]
    assert own.named_paths("/usr/lib/python3/torch/nn.py venv/lib/site-packages/torch/nn.py") == []


def test_a_deleted_module_is_named_with_the_files_that_still_import_it(project):
    assert own.find("utils", project).kind == own.ELSEWHERE         # it is there: the run looks somewhere else
    (project / "utils.py").unlink()
    found = own.find("utils", project)
    assert (found.kind, found.place, found.importers) == (own.MOVED, "utils.py", ("blog/posts.py",))
    (project / "utils").mkdir()
    (project / "utils/__init__.py").write_text("")                  # turned into a package of the same name
    assert getattr(own.find("utils", project), "kind", "") != own.MOVED


def test_outside_git_the_files_of_the_turn_say_it(tmp_path):
    assert own.find("utils", tmp_path) is None
    assert own.find("utils", tmp_path, changed=["utils.py"]).kind == own.MOVED


def test_a_module_the_request_names_is_to_write_and_a_library_stays_a_library(project):
    found = own.find("textkit.strings", project, importer="blog/posts.py", text=SPLIT)
    assert (found.kind, found.place) == (own.TO_WRITE, "textkit/strings.py")
    assert own.find("flask", project, text="write app.py with flask, see https://github.com/pallets/flask/") is None
    assert own.find("redis", project, importer="blog/posts.py", text="write utils/redis.py on top of redis") is None
    assert own.find("redis", project, importer="utils/redis.py", text="write utils/redis.py on top of redis") is None
    assert own.find("redis", project) is None                       # tests/redis/ tests the library


def test_a_module_out_of_reach_is_told_with_its_place(project):
    found = own.find("shop", project, importer="tests/redis/test_store.py")
    assert (found.kind, found.place) == (own.ELSEWHERE, "backend/shop/")


def test_the_card_the_hint_and_the_failure_note_say_the_same(project):
    card = "[API card]\n- textkit.slugify: module 'textkit' is NOT INSTALLED for the project's Python (install it)\n" \
           "- flask.Flask: module 'flask' is NOT INSTALLED for the project's Python (install it)"
    text = own.own_card(card, project, str(project / "blog/posts.py"), SPLIT)
    assert "'textkit' is no package to install" in text and "module 'flask' is NOT INSTALLED" in text
    (project / "utils.py").unlink()
    facts = LoopFacts(tools_available={"install_package"}, root=project, request=SPLIT)
    for module, expected in (("utils", "Change the import in blog/posts.py"), ("textkit", "not written yet")):
        hint = advise(facts, "run_python", {}, False, MISSING.format(module))
        assert expected in hint and "install_package" not in hint and not hint.endswith("...")
    assert "install_package ['flask']" in advise(facts, "run_python", {}, False, MISSING.format("flask"))
    note = classified_details(project, ["blog/posts.py"], {"a": MISSING.format("utils"), "b": MISSING.format("flask")},
                              ["a", "b"])
    assert "- import ['utils' is no package to install" in note and "- dependency [flask]" in note


def test_the_plan_names_the_files_to_write_too(project):
    facts = LoopFacts(tools_available={"install_package"}, root=project, request="reorganise the code")
    advise(facts, "update_todos", {"todos": [{"text": "write textkit/strings.py"}]}, True, "ok")
    assert "not written yet" in advise(facts, "run_python", {}, False, MISSING.format("textkit"))


def test_writing_the_module_is_never_refused_for_the_missing_library(tmp_path):
    gates = procedure_gates.ProcedureGates(plan_required=False, tests_limit=0, library_gate=True)
    gates.observe_card(tmp_path / "app.py", "module 'helpers' is NOT INSTALLED for")
    tools = {"install_package"}
    assert gates.refusal("write_file", {"path": "other.py"}, tools, False, tmp_path)[1] == "library"
    assert gates.refusal("write_file", {"path": "helpers/text.py"}, tools, False, tmp_path) == ("", "")
    assert gates.refusal("write_file", {"path": "other.py"}, tools, False, tmp_path) == ("", "")


def _changes(old, new, request):
    test = "from money import show\n\ndef test_show():\n    assert show(1234.56) == {}\n"
    return compare(file_facts("t.py", test.format(old)), file_facts("t.py", test.format(new)), True, request=request)


def test_an_expected_value_the_request_states_is_not_a_weakening():
    request = "Prices must read 1.234,56 € instead of 1234.56 in every page"
    assert _changes("'1234.56'", "'1.234,56 €'", request) == []
    assert "expected values changed" in _changes("'1234.56'", "'1.234,57 €'", request)[0]
    assert "expected values changed" in _changes("'1234.56'", "'1.234,56 €'", "")[0]
    assert "expected values changed" in _changes("5", "6", "add 6 rows")[0]            # too short to mean it
