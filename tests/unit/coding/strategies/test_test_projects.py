"""Tests the root of a folder does not show: node's own file names, a project in a subfolder, nested Python tests."""

from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace

import pytest

from engine.coding.strategies import test_projects as projects
from engine.coding.strategies.test_runner import NoTests, no_tests_advice, node_test_files, plan_tests
from engine.coding.strategies.test_targets import no_match_text
from engine.coding.verification.frameworks import plan_run
from engine.coding.verification.frameworks.detection import detect_framework, js_test_files
from engine.coding.verification.loop_hooks import classify_shell_run
from engine.tools.code.tests import _plan

NODE = "const test = require('node:test');\n"
SETTINGS = SimpleNamespace(python_executable=sys.executable, verification_command="")


def write(root, files):
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


@pytest.fixture(autouse=True)
def every_runner_is_installed(monkeypatch):
    monkeypatch.setattr("engine.coding.strategies.test_runner.shutil.which", lambda name: f"/usr/bin/{name}")


@pytest.mark.parametrize("name", ["a.test.cjs", "a.spec.js", "test.js", "test-a.mjs", "a_test.js", "a-test.cjs", "test/a.js",
                                  "lib/tests/b/a.js"])
def test_node_finds_its_own_names(tmp_path, name):
    write(tmp_path, {name: NODE})
    assert node_test_files(tmp_path) == js_test_files(tmp_path) == [name]


def test_a_helper_or_another_runner_is_not_a_node_test(tmp_path):
    write(tmp_path, {"test/helper.js": "module.exports = 1\n", "test.js": "describe('x', () => {})\n", "latest.js": NODE,
                     "node_modules/p/test.js": NODE})
    assert node_test_files(tmp_path) == []


def go(folder):
    return {f"{folder}/go.mod": "module ex.com/s\n", f"{folder}/s_test.go": "package s\n"}


@pytest.mark.parametrize("target, command", [
    ("", ["go", "test", "-v", "./..."]), ("srv", ["go", "test", "-v", "./..."]), ("srv/s_test.go", ["go", "test", "-v", "."]),
    ("srv/s_test.go::TestS", ["go", "test", "-v", "-run", "^TestS$", "."])])
def test_a_module_in_a_subfolder(tmp_path, target, command):
    write(tmp_path, {"README.md": "", **go("srv")})
    plan, root, _ = _plan(tmp_path, target, SETTINGS, tmp_path / "j.xml", NoTests())
    assert (plan.command, root) == (command, tmp_path / "srv")


def test_several_projects_are_named_and_one_is_chosen_by_its_file(tmp_path):
    write(tmp_path, {**go("srv"), "one/pyproject.toml": "[project]\n", "one/tests/test_o.py": "def test_o(): pass\n"})
    why = NoTests()
    plan, _, _ = _plan(tmp_path, "", SETTINGS, tmp_path / "j.xml", why)
    assert plan is None and "one, srv" in why.reason and 'path "one"' in why.reason
    plan, root, target = _plan(tmp_path, "one/tests/test_o.py", SETTINGS, tmp_path / "j.xml", NoTests())
    assert (plan.framework, root, target) == ("pytest", tmp_path / "one", "tests/test_o.py")


def test_a_javascript_file_never_goes_to_pytest(tmp_path):
    write(tmp_path, {"pyproject.toml": "", "tests/test_p.py": "def test_p(): pass\n", "web/a.test.js": NODE,
                     "web/package.json": '{"scripts": {"test": "node --test"}}'})
    plan, root, target = _plan(tmp_path, "web/a.test.js", SETTINGS, tmp_path / "j.xml", NoTests())
    assert (plan.framework, root, target) == ("npm", tmp_path / "web", "a.test.js")
    plan, root, _ = _plan(tmp_path, "tests/test_p.py", SETTINGS, tmp_path / "j.xml", NoTests())
    assert (plan.framework, root) == ("pytest", tmp_path)


def test_nested_python_tests_come_last(tmp_path):
    write(tmp_path, {"pkg/sub/test_x.py": "def test_a(): pass\n"})
    assert plan_tests(tmp_path, "", "python", tmp_path / "j.xml").framework == "pytest"
    write(tmp_path, {"go.mod": "module x\n"})
    assert plan_tests(tmp_path, "", "python", tmp_path / "j.xml").framework == "go"


def test_a_target_outside_or_missing_belongs_to_no_project(tmp_path):
    write(tmp_path, {"p/pyproject.toml": "", "p/a.py": ""})
    assert projects.project_of(tmp_path / "p", "../p/a.py") is None
    assert projects.project_of(tmp_path, "nope/a.py") is None and projects.project_of(tmp_path, "") is None


UNITTEST = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(1, 2)\n"
NAMES = "python_files=test_*.py *_test.py tests.py"


@pytest.mark.parametrize("name", ["tests.py", "app/tests.py"])
def test_a_project_whose_tests_are_in_tests_py(tmp_path, name):
    write(tmp_path, {"calc.py": "", name: UNITTEST})
    plan = plan_tests(tmp_path, "", sys.executable, tmp_path / "j.xml")
    assert plan.framework == "pytest" and NAMES in plan.command
    found = detect_framework(tmp_path, sys.executable)
    assert found.name == "pytest" and NAMES in plan_run(found, tmp_path, tmp_path / "out").command
    run = subprocess.run(plan.command, cwd=tmp_path, capture_output=True, text=True)
    assert "1 failed" in run.stdout


def test_the_projects_own_names_are_never_changed(tmp_path):
    write(tmp_path, {"tests.py": UNITTEST, "test_b.py": "def test_b(): pass\n"})
    assert NAMES not in plan_tests(tmp_path, "", sys.executable, tmp_path / "j.xml").command
    assert projects.python_files_option(write(tmp_path / "x", {"tests.py": "URL = 'http://x'\n"})) == []


def test_django_is_told_its_own_command(tmp_path):
    write(tmp_path, {"manage.py": "from django.core.management import execute_from_command_line\n", "app/tests.py": UNITTEST})
    assert plan_tests(tmp_path, "", sys.executable, tmp_path / "j.xml") is None
    assert detect_framework(tmp_path, sys.executable) is None
    assert "python manage.py test" in no_tests_advice(tmp_path)


@pytest.mark.parametrize("command, kind", [("python manage.py test", "test"), ("cd x && python3 manage.py test app", "test"),
                                           ("python manage.py migrate", ""), ("python tests/runtests.py", "test"),
                                           ("python main.py test", "")])
def test_the_commands_of_a_django_project(command, kind):
    assert classify_shell_run(command).kind == kind


@pytest.mark.parametrize("reads", [True, False])
def test_typescript_tests_only_on_a_node_that_reads_them(tmp_path, monkeypatch, reads):
    monkeypatch.setattr(projects, "_reads_typescript", lambda node: reads)
    write(tmp_path, {"calc.test.ts": NODE, "package.json": "{}"})
    expected = ["calc.test.ts"] if reads else []
    assert node_test_files(tmp_path) == js_test_files(tmp_path) == expected
    assert reads or "TypeScript" in no_tests_advice(tmp_path)


def test_a_test_script_without_test_functions_is_explained(tmp_path):
    write(tmp_path, {"test_calc.py": "def main():\n    assert 1 == 2\nif __name__ == '__main__':\n    main()\n"})
    text = no_match_text("pytest", tmp_path, "")
    assert "nothing is verified" in text and "python test_calc.py" in text
