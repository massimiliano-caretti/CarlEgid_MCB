"""
The engine side of the Python language pack (engine/coding/python_pack): no model, no CarlEgid, no network.

  - detection of a Python project (manifests, loose code, src/ layout) and of other ecosystems; the environment manager;
    the project's interpreter in the POSIX and Windows layouts; notebook / data projects;
  - the standard-library analyses: complexity, duplicates, docstrings, annotations, asyncio / thread pitfalls,
    migrations;
  - the runners: targets, environment commands per manager, parsers (mypy stubs, pyright, radon, vulture, coverage),
    notebooks to scripts, wheels / sdists, pyproject checks;
  - the driver scripts really run (cProfile, tracemalloc, pdb) on a tiny script with this interpreter;
  - the python instruction pack: loaded, matched by keyword, and gone (index, match, load) while python.pack is off.
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

from engine.coding.python_pack import analysis, project, runners

ROOT = Path(__file__).resolve().parents[4]


def _write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


# --------------------------------------------------------------------------- #
# Projects
# --------------------------------------------------------------------------- #

def test_python_project_detection(tmp_path):
    assert project.is_python_project(_write(tmp_path / "a", {"pyproject.toml": "[project]\nname='a'\n"}))
    assert project.is_python_project(_write(tmp_path / "b", {"calc.py": "x = 1\n"}))
    assert project.is_python_project(_write(tmp_path / "c", {"src/pkg/core.py": "x = 1\n"}))
    assert project.is_python_project(_write(tmp_path / "d", {"requirements-dev.txt": "pytest\n"}))
    assert project.is_python_project(_write(tmp_path / "e", {"analysis.ipynb": "{}"}))
    js = _write(tmp_path / "js", {"package.json": "{}", "build.py": "x = 1\n"})
    assert not project.is_python_project(js)                         # another ecosystem's manifest wins
    assert not project.is_python_project(_write(tmp_path / "docs", {"README.md": "hi"}))
    assert not project.is_python_project(tmp_path / "missing") and not project.is_python_project(None)


def test_manager_interpreter_and_data(tmp_path):
    assert project.manager(_write(tmp_path / "uv", {"uv.lock": "", "pyproject.toml": ""})) == "uv"
    assert project.manager(_write(tmp_path / "po", {"pyproject.toml": "[tool.poetry]\nname='x'\n"})) == "poetry"
    assert project.manager(_write(tmp_path / "co", {"environment.yml": "name: x\n"})) == "conda"
    assert project.manager(_write(tmp_path / "pip", {"requirements.txt": "requests\n"})) == "pip"
    assert project.manager(_write(tmp_path / "none", {"calc.py": ""})) == ""
    windows = _write(tmp_path / "win", {".venv/Scripts/python.exe": ""})
    assert project.project_python(windows, "/agent/python") == str(windows / ".venv" / "Scripts" / "python.exe")
    assert project.project_python(tmp_path / "none", "/agent/python") == "/agent/python"
    assert project.works_with_data(_write(tmp_path / "ds", {"requirements.txt": "pandas>=2\nrequests\n"}))
    assert project.works_with_data(_write(tmp_path / "nb", {"notebooks/explore.ipynb": "{}"}))
    assert not project.works_with_data(tmp_path / "pip")
    assert project.test_layout(_write(tmp_path / "t", {"tests/conftest.py": "", "pytest.ini": ""})) == \
        "pytest configured, conftest.py fixtures, tests/"


def test_missing_program_message_names_the_command(monkeypatch):
    from engine.domains.framework import dependencies

    monkeypatch.setattr(dependencies, "current_os", lambda: "windows")
    text = project.missing("uv")
    assert "winget install --id=astral-sh.uv" in text and "Do not install it yourself" in text
    text = project.missing("mypy", "/p/.venv/bin/python")
    assert "`pip install mypy`" in text and "/p/.venv/bin/python -m pip install mypy" in text


# --------------------------------------------------------------------------- #
# Standard-library analyses
# --------------------------------------------------------------------------- #

CODE = '''"""Module doc."""
import asyncio
import threading
import time

COUNT = 0


def branchy(x, y):
    if x and y:
        return 1
    for i in range(x):
        if i % 2:
            continue
    while y:
        y -= 1
    return [v for v in range(3) if v]


def copy_a(items):
    total = 0
    for item in items:
        total += item
    print(total)
    return total


def copy_b(values):
    acc = 0
    for value in values:
        acc += value
    print(acc)
    return acc


async def fetch():
    time.sleep(1)
    asyncio.create_task(worker())
    worker()
    await worker()


async def worker():
    """Documented."""
    return 1


def bump():
    global COUNT
    COUNT += 1


threading.Thread(target=bump).start()
'''


def test_analyses(tmp_path):
    root = _write(tmp_path / "p", {"mod.py": CODE, "tests/test_mod.py": "def test_x():\n    pass\n"})
    files = analysis.python_files(root)
    assert [f.name for f in files] == ["mod.py", "test_mod.py"]
    top = analysis.complexity(root, files)[0]
    assert (top.name, top.value) == ("branchy", 8) and analysis.grade(8) == "B"
    groups = analysis.duplicates(root, files)
    assert [[f.name for f in group] for group in groups] == [["copy_a", "copy_b"]]
    documented, total, missing = analysis.docstrings(root, files)
    assert (documented, total) == (2, 9) and any(m.name == "branchy" for m in missing)
    checked, unannotated = analysis.annotations(root, [root / "mod.py"])
    assert checked == 6 and "unannotated: x, y" in next(f.detail for f in unannotated if f.name == "branchy")
    pitfalls = [f.detail for f in analysis.async_pitfalls(root, files)]
    assert any("blocking time.sleep()" in p for p in pitfalls)
    assert any("coroutine worker() called without await" in p for p in pitfalls)
    assert sum("called without await" in p for p in pitfalls) == 1              # passed to create_task / awaited: fine
    assert any("task created and dropped" in p for p in pitfalls)
    assert any("changes the global(s) COUNT without a lock" in p for p in pitfalls)


def test_duplicates_keep_global_names_and_stored_coroutines_are_not_flagged(tmp_path):
    body = "    total = 0\n    for item in items:\n        total += {f}(item)\n    print(total)\n    return total\n"
    code = ("import asyncio\n\n"
            "def total_len(items):\n" + body.format(f="len") + "\n\n"
            "def total_abs(items):\n" + body.format(f="abs") + "\n\n"
            "async def job():\n    return 1\n\n\n"
            "async def main():\n    pending = job()\n    jobs = [job(), job()]\n    await asyncio.gather(*jobs)\n"
            "    return await pending\n")
    root = _write(tmp_path / "d", {"mod.py": code})
    files = analysis.python_files(root)
    assert analysis.duplicates(root, files) == []                 # len(...) and abs(...): not the same code
    assert not any("without await" in f.detail for f in analysis.async_pitfalls(root, files))


def test_migrations_only_for_imported_libraries(tmp_path):
    root = _write(tmp_path / "m", {
        "models.py": "from pydantic import BaseModel, validator\nclass A(BaseModel):\n    class Config:\n"
                     "        frozen = True\n    @validator('x')\n    def v(cls, x):\n        return x\n"
                     "a = A.parse_obj({})\nprint(a.dict())\n",
        "db.py": "import sqlalchemy\nrows = session.query(User).all()\n",
        "plain.py": "d = data.dict()\nquery = db.query('x')\nimport datetime\nnow = datetime.datetime.utcnow()\n"})
    found = analysis.migrations(root, analysis.python_files(root))
    by_file = {}
    for item in found:
        by_file.setdefault(item.path, []).append(item.name)
    assert by_file["models.py"].count("pydantic v2") == 4
    assert by_file["db.py"] == ["SQLAlchemy 2"] and by_file["plain.py"] == ["Python 3"]


# --------------------------------------------------------------------------- #
# Runners
# --------------------------------------------------------------------------- #

def test_targets_and_environment_commands(tmp_path):
    assert runners.target_of("app.py --n 3") == ("script", "app.py", ["--n", "3"])
    assert runners.target_of("-m pkg.cli run") == ("module", "pkg.cli", ["run"])
    assert runners.target_of("tests/test_a.py::test_b") == ("module", "pytest",
                                                          ["-q", "-p", "no:cacheprovider", "-s", "tests/test_a.py::test_b"])
    root = _write(tmp_path / "r", {"requirements.txt": "x\n", "environment.yml": "name: x\n"})
    assert runners.env_command("uv", "add", ["httpx"], "", "py", "/bin/uv", root) == ["/bin/uv", "add", "httpx"]
    assert runners.env_command("uv", "create", [], "3.12", "py", "uv", root) == ["uv", "venv", "--python", "3.12"]
    assert runners.env_command("poetry", "sync", [], "", "py", "poetry", root) == ["poetry", "install", "--sync"]
    assert runners.env_command("conda", "sync", [], "", "py", "conda", root) == \
        ["conda", "env", "update", "--file", "environment.yml"]
    assert "conda-lock" in runners.env_command("conda", "lock", [], "", "py", "conda", root)
    assert runners.env_command("pip", "sync", [], "", "/v/python", "", root) == \
        ["/v/python", "-m", "pip", "install", "-r", "requirements.txt"]
    assert "needs the package names" in runners.env_command("uv", "add", [], "", "py", "uv", root)
    assert runners.valid_requirements(["requests>=2", "--index-url=x", "-e.", "x; rm"]) == ["requests>=2"]


def test_parsers(tmp_path):
    root = tmp_path
    assert runners.stub_hints('error: Library stubs not installed for "yaml"\nnote: Hint: "python3 -m pip install '
                              'types-PyYAML"') == ["types-PyYAML"]
    pyright = json.dumps({"generalDiagnostics": [{"file": str(root / "a.py"), "severity": "error", "rule":
                                                  "reportArgumentType", "message": "bad\nmore",
                                                  "range": {"start": {"line": 4}}}],
                          "summary": {"errorCount": 1, "warningCount": 0, "filesAnalyzed": 3}})
    problems, summary = runners.parse_pyright("noise\n" + pyright, root)
    assert problems == ["a.py:5 error [reportArgumentType]: bad"] and summary["filesAnalyzed"] == 3
    radon = json.dumps({str(root / "m.py"): [{"name": "f", "lineno": 3, "complexity": 12, "rank": "C",
                                              "classname": "K"}]})
    assert runners.parse_radon_cc(radon, root) == [(12, "m.py:3 K.f (C)")]
    assert runners.parse_vulture(f"{root}/m.py:9: unused function 'g' (60% confidence)", root) == \
        ["m.py:9 unused function 'g' (60% confidence)"]
    coverage = json.dumps({"totals": {"percent_covered": 81.25},
                           "files": {"m.py": {"summary": {"percent_covered": 50.0}, "missing_lines": [3, 4, 5, 9]}}})
    total, files = runners.parse_coverage_json(coverage, root)
    assert total == 81.25 and files == [(50.0, "m.py", [3, 4, 5, 9])]
    assert runners.line_ranges([1, 2, 3, 7, 9, 10]) == "1-3, 7, 9-10"


def test_notebooks_and_packages(tmp_path):
    notebook = {"metadata": {"kernelspec": {"language": "python"}}, "cells": [
        {"cell_type": "markdown", "source": ["# Title\n", "text"]},
        {"cell_type": "code", "source": "%matplotlib inline\nx = 1\nprint(x)"}]}
    script = runners.notebook_to_script(json.dumps(notebook))
    assert "# # Title\n# text" in script and "# %matplotlib inline  (IPython magic)" in script and "x = 1" in script
    wheel = tmp_path / "calc-0.1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("calc/__init__.py", "")
        archive.writestr("calc/__pycache__/x.pyc", "")
        archive.writestr("calc-0.1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: calc\nVersion: 0.1.0\n"
                                                           "Requires-Dist: numpy>=1\n\nlong description")
    report = runners.inspect_package(wheel)
    text = report.text()
    assert "wheel: calc 0.1.0" in text and "numpy>=1" in text
    assert any("do not belong" in p for p in report.problems) and "Requires-Python not declared" in report.problems
    sdist = tmp_path / "calc-0.1.0.tar.gz"
    with tarfile.open(sdist, "w:gz") as archive:
        data = b"Metadata-Version: 2.1\nName: calc\nVersion: 0.1.0\nRequires-Python: >=3.10\n"
        info = tarfile.TarInfo("calc-0.1.0/PKG-INFO")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    assert runners.inspect_package(sdist).problems == []
    root = _write(tmp_path / "pkg", {"pyproject.toml": "[project]\nname = 'calc'\nversion = '0.1'\n"})
    problems = runners.check_pyproject(root)
    assert "no [build-system] table (build backend undeclared)" in problems and "[project] has no readme" in problems
    assert "no changelog (CHANGELOG.md)" in problems


# --------------------------------------------------------------------------- #
# Drivers, really run (this interpreter, a tiny script)
# --------------------------------------------------------------------------- #

SCRIPT = ("def slow(n):\n    total = 0\n    for i in range(n):\n        total += i * i\n    return total\n\n\n"
          "def main():\n    print('result', slow(20000))\n\n\nif __name__ == '__main__':\n    main()\n")


def _drive(tmp_path, driver: str, *args: str) -> dict:
    run = subprocess.run([sys.executable, "-c", driver, *args], capture_output=True, text=True, cwd=tmp_path,
                         timeout=60)
    result = runners.driver_result(run.stdout)
    assert result is not None, run.stderr[-2000:]
    return result


def test_drivers_profile_memory_debug(tmp_path):
    (tmp_path / "app.py").write_text(SCRIPT)
    kind, target, argv = runners.target_of("app.py")
    # 60 rows: on a loaded machine the cold imports can outrank the script's own function in cumulative time
    profile = _drive(tmp_path, runners.PROFILE_DRIVER, kind, target, str(tmp_path / "out.prof"), "60", json.dumps(argv))
    names = [row["function"] for row in profile["rows"]]
    assert profile["exit"] == 0 and "slow" in names and "_run_target" not in names and (tmp_path / "out.prof").is_file()
    assert any("slow (app.py:1)" in line for line in runners.profile_rows_text(profile["rows"], tmp_path))
    memory = _drive(tmp_path, runners.MEMORY_DRIVER, kind, target, "5", json.dumps(argv))
    assert memory["exit"] == 0 and memory["peak_kib"] > 0
    commands = runners.debug_commands(["app.py:4"], ["p i", "next", "p total", "where"])
    assert commands[0] == "break app.py:4" and commands[1] == "continue" and commands[-1] == "quit"
    debug = _drive(tmp_path, runners.DEBUG_DRIVER, kind, target, json.dumps(argv), json.dumps(commands))
    transcript = debug["transcript"]
    assert "Breakpoint 1 at" in transcript and "app.py(4)slow()" in transcript and "main()" in transcript


# --------------------------------------------------------------------------- #
# The python instruction pack
# --------------------------------------------------------------------------- #

def test_instruction_pack_matched_and_gated_by_its_setting(tmp_path):
    from engine.agents.prompts.instruction_packs import MAX_PACK_CHARS, InstructionPackLibrary

    settings = SimpleNamespace(python=SimpleNamespace(pack=True))
    library = InstructionPackLibrary(ROOT / "config" / "instruction_packs", tmp_path / "none",
                                     settings=lambda: settings)
    pack = library.get("python")
    assert pack is not None and pack.requires == "python.pack" and len(pack.content) < MAX_PACK_CHARS
    assert [p.name for p in library.match("run pytest inside the venv and fix the failures")] == ["python"]
    assert [p.name for p in library.match("crea un ambiente virtuale con poetry")] == ["python"]
    assert "- python: " in library.index_text()
    assert [p.name for p in library.match("this function is too slow, optimize it")] == ["algorithms"]
    with_pack = library.index_text()
    settings.python.pack = False
    assert library.get("python") is None and library.match("run pytest in the venv") == []
    without = library.index_text()
    assert "- python: " not in without
    assert without == "\n".join(line for line in with_pack.splitlines() if not line.startswith("- python: "))
    assert InstructionPackLibrary(ROOT / "config" / "instruction_packs", tmp_path / "none").get("python") is not None


# --------------------------------------------------------------------------- #
# Code-side dispatch: failing-test id patterns per language (a table, no if-chain)
# --------------------------------------------------------------------------- #

def test_failing_test_patterns_table(monkeypatch):
    import re

    from engine.coding.analysis import localization

    text = ("FAILED tests/test_a.py::test_x - assert 1\ntest util::adds ... FAILED\nFAIL: test_y (pkg.TestB)\n"
            "--- FAIL: TestGo (0.00s)\n FAIL src/a.test.ts\n")
    assert localization.failing_test_ids(text) == ["tests/test_a.py::test_x", "util::adds", "pkg.TestB.test_y",
                                                   "TestGo", "src/a.test.ts"]
    assert [language for language, _, _ in localization.FAILING_TEST_PATTERNS] == \
        ["python", "python", "python", "rust", "python", "go", "javascript"]
    monkeypatch.setattr(localization.frames, "FAILING_TEST_PATTERNS", list(localization.FAILING_TEST_PATTERNS))
    pattern = re.compile(r"^Test Failed: (?P<id>\S+)", re.MULTILINE)
    localization.register_failing_test_pattern("julia", pattern, lambda m: m.group("id"))
    localization.register_failing_test_pattern("julia", pattern, lambda m: m.group("id"))      # once
    assert localization.failing_test_ids("Test Failed: add\n--- FAIL: TestGo") == ["TestGo", "add"]
    assert len(localization.FAILING_TEST_PATTERNS) == 8
