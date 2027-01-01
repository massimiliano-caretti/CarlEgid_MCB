"""Projects with several languages: every changed file is tested by its own suite (other_suites.py)."""

from __future__ import annotations

import asyncio
import shutil
import sys
from pathlib import Path

import pytest

from engine.coding.verification.frameworks import Framework
from engine.coding.verification.other_suites import owns, split
from engine.coding.verification.session import VerificationSession

needs_node = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
CALC = "def add(a, b):\n    return a + b\n"
PY = {"calc.py": CALC, "conftest.py": "", "tests/test_calc.py": "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"}
PACKAGE = '{"name": "x", "type": "module", "scripts": {"test": "node --test"}}'
FMT = "export const f = x => x + 1\n"
FMT_TEST = ("import test from 'node:test'\nimport a from 'node:assert'\nimport {f} from './fmt.js'\n"
            "test('adds one', () => a.equal(f(1), 2))\n")


def js(folder: str) -> dict[str, str]:
    return {f"{folder}package.json": PACKAGE, f"{folder}fmt.js": FMT, f"{folder}fmt.test.js": FMT_TEST}


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def turn(root: Path, tmp_path: Path, edits: dict[str, str], level: str = "standard"):
    session = VerificationSession(root, level=level, python=sys.executable, work_dir=tmp_path / "work")

    async def go():
        await session.before_edit([root / name for name in edits])
        write(root, edits)
        for name in edits:
            session.note_edit(root / name)
        return await session.finalize()

    report = asyncio.run(go())
    session.cleanup()
    return session, report, {f.kind: f for f in report.findings}


@needs_node
def test_python_broken_beside_a_green_node_suite(tmp_path):
    root = write(tmp_path / "p", {**PY, "package.json": PACKAGE, "web/fmt.js": FMT, "web/fmt.test.js": FMT_TEST})
    session, report, found = turn(root, tmp_path, {"calc.py": CALC.replace("+", "*")})
    assert not report.ok and found["regression"].confirmed
    assert found["regression"].test_ids == ["pytest: tests/test_calc.py::test_add"]
    assert session.evidence.summary()["tests_status"] == "failed"


@needs_node
def test_frontend_broken_beside_a_green_python_suite(tmp_path):
    root = write(tmp_path / "p", {**PY, **js("frontend/")})
    session, report, found = turn(root, tmp_path, {"frontend/fmt.js": FMT.replace("1", "2")})
    assert not report.ok and found["regression"].confirmed and "frontend: " in found["regression"].test_ids[0]


@needs_node
def test_both_languages_right_and_a_red_one_from_before(tmp_path):
    root = write(tmp_path / "p", {**PY, **js("frontend/")})
    session, report, found = turn(root, tmp_path, {"frontend/fmt.js": FMT + "// note\n", "calc.py": CALC + "\nLIMIT = 1\n"})
    assert report.ok and session.evidence.summary()["tests_status"] == "passed"
    assert [r.source for r in session.evidence.records].count("other_suite") == 1       # green: run once
    broken = write(tmp_path / "q", {**PY, **js("frontend/"), "frontend/fmt.js": "export const f = x => x + 5\n"})
    session, report, found = turn(broken, tmp_path, {"frontend/fmt.js": "export const f = x => x + 5\n// note\n"})
    assert report.ok and "pre_existing" in found and "regression" not in found
    assert session.evidence.summary()["tests_status"] == "only_pre_existing_failures"


@needs_node
def test_a_changed_language_without_tests_is_said(tmp_path):
    root = write(tmp_path / "p", {**PY, "web/page.js": "export const a = 1\n"})
    session, report, found = turn(root, tmp_path, {"web/page.js": "export const a = 2\n"})
    assert "web/page.js" in found["not_run"].details


@needs_node
def test_a_new_test_of_the_other_language_is_not_a_regression(tmp_path):
    root = write(tmp_path / "p", {**PY, **js("frontend/")})
    more = FMT_TEST + "test('of nothing', () => a.equal(f(null), 7))\n"
    session, report, found = turn(root, tmp_path, {"frontend/fmt.js": FMT + "// note\n", "frontend/fmt.test.js": more})
    assert "regression" not in found and "not_yet_green" in found


def test_one_language_runs_nothing_more(tmp_path):
    root = write(tmp_path / "p", PY)
    session, report, found = turn(root, tmp_path, {"calc.py": CALC + "\nLIMIT = 1\n"})
    assert report.ok and not any(r.source == "other_suite" for r in session.evidence.records)


def test_the_nearest_folder_with_a_manifest_owns_a_file(tmp_path):
    root = write(tmp_path / "p", {**{f"svc/{k}": v for k, v in PY.items()}, "svc/pyproject.toml": "[project]\nname='s'\n",
                                  "svc/pkg/mod.py": "A = 1\n", "svc/pkg/test_mod.py": "def test_a():\n    pass\n"})
    suites, without = split(root, ["svc/pkg/mod.py", "readme.py"], Framework("node", root), sys.executable)
    assert [(s.folder, s.framework.name, s.changed) for s in suites] == [("svc", "pytest", ["svc/pkg/mod.py"])]
    assert without == [] or without == ["readme.py"]


@pytest.mark.parametrize("framework, language, expected", [
    (Framework("node", Path(".")), "python", False), (Framework("pytest", Path(".")), "python", True),
    (Framework("command", Path("."), command="./check"), "js", True), (Framework("make", Path(".")), "go", True),
    (Framework("npm", Path("."), extra={"script": "pytest && mocha"}), "python", True),
    (Framework("npm", Path("."), extra={"script": "mocha"}), "python", False), (None, "js", False),
])
def test_what_the_first_framework_already_covers(framework, language, expected):
    assert owns(framework, language) is expected
