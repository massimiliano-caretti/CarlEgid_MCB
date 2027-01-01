"""
Review R10 (engine/coding/verification, engine/coding/assist): regressions of the defects found in the line-by-line
review (OS separators, bounded walks, summary counts, wrapper scripts, malformed inputs, cache staleness).
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

from engine.coding.assist.api import go_resolve
from engine.coding.assist.api.js_resolve import dts_entries
from engine.coding.assist.api.model import ApiName
from engine.coding.verification import build_adapters as ba
from engine.coding.verification import frameworks as fw
from engine.coding.verification import impact
from engine.coding.verification.adapters import commands
from engine.coding.verification.app_check import RunningApp
from engine.coding.verification.coverage import executed_and_missing
from engine.coding.verification.findings import _ranges
from engine.coding.verification.redgreen import TurnChanges
from engine.coding.verification.session import VerificationSession
from engine.coding.verification.symbol_check import ProjectModules


def write(root: Path, files: dict[str, str]) -> Path:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


# --------------------------------------------------------------------------- #
# frameworks.py
# --------------------------------------------------------------------------- #

def test_python_env_uses_the_platform_path_separator(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    monkeypatch.setattr(fw.os, "pathsep", ";")
    assert fw.python_env(tmp_path)["PYTHONPATH"] == f"{tmp_path};{tmp_path / 'src'}"


def test_js_test_files_never_enters_dependency_folders(tmp_path, monkeypatch):
    write(tmp_path, {"src/a.test.js": "", "node_modules/lib/b.test.js": "", "node_modules/lib/deep/c.js": "",
                     "build/d.spec.ts": ""})
    visited: list[str] = []
    real_walk = os.walk

    def recording_walk(top, *args, **kwargs):
        for directory, subdirs, files in real_walk(top, *args, **kwargs):
            visited.append(Path(directory).relative_to(tmp_path).as_posix())
            yield directory, subdirs, files

    monkeypatch.setattr(fw.os, "walk", recording_walk)
    assert fw.js_test_files(tmp_path) == ["src/a.test.js"]
    assert not any(part.startswith(("node_modules", "build")) for part in visited)


# --------------------------------------------------------------------------- #
# impact.py
# --------------------------------------------------------------------------- #

def test_go_selection_reads_every_file_once(tmp_path, monkeypatch):
    files = {"go.mod": "module example.com/app\n", "a/a.go": "package a\n", "b/b.go": "package b\n",
             "c/c.go": 'package c\nimport "example.com/app/a"\n', "c/c_test.go": "package c\n",
             "d/d.go": 'package d\nimport "example.com/app/c"\n', "d/d_test.go": "package d\n"}
    write(tmp_path, files)
    reads: dict[str, int] = {}
    real_read = Path.read_text

    def counting_read(self, *args, **kwargs):
        reads[self.name] = reads.get(self.name, 0) + 1
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counting_read)
    selection = impact._go_selection(tmp_path, ["a/a.go", "b/b.go"], "example.com/app")
    assert selection.packages == ["./c", "./d"]                 # c imports a, d imports c (second level)
    assert max(reads.values()) == 1


def test_python_import_cache_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(impact, "MAX_IMPORT_CACHE", 2)
    impact._py_imports_cache.clear()
    for index in range(5):
        path = tmp_path / f"m{index}.py"
        path.write_text("import os\n")
        assert impact._python_imports(path, path.name) == ["os"]
    assert len(impact._py_imports_cache) <= 2


# --------------------------------------------------------------------------- #
# adapters
# --------------------------------------------------------------------------- #

def test_mix_counts_add_doctests_and_properties_to_the_tests():
    output = "Finished in 0.1 seconds\n2 doctests, 1 property, 5 tests, 1 failure, 2 excluded\n"
    assert ba.adapter_counts(output, "mix") == {"passed": 5, "failed": 1, "skipped": 2, "errors": 0}
    assert ba.adapter_counts("3 tests, 1 failure, 1 skipped\n", "mix") == {"passed": 1, "failed": 1, "skipped": 1,
                                                                         "errors": 0}
    assert ba.adapter_counts("1 doctest, 3 tests, 0 failures\n", "mix")["passed"] == 4


def test_workspace_script_runs_with_the_resolved_bash(tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "bash_argv", lambda script: ["resolved-bash", "-c", script])
    framework = fw.Framework("jsworkspace", tmp_path, tool="npm", packages={"packages/a": "a"})
    planned = commands.plan_adapter(framework, tmp_path, tmp_path / "art", [], [], [], {})
    assert planned.command[:2] == ["resolved-bash", "-c"] and "packages/a" in planned.command[2]


def test_build_wrapper_of_windows_is_the_batch_script(tmp_path):
    write(tmp_path, {"gradlew": "", "gradlew.bat": "", "mvnw": ""})
    assert ba.wrapper_script(tmp_path, "gradlew", windows=True) == tmp_path / "gradlew.bat"
    assert ba.wrapper_script(tmp_path, "gradlew", windows=False) == tmp_path / "gradlew"
    assert ba.wrapper_script(tmp_path, "mvnw", windows=True) == tmp_path / "mvnw"      # no mvnw.cmd: the script


def test_workspace_globs_outside_the_project_are_ignored(tmp_path):
    write(tmp_path, {"proj/packages/a/package.json": "{}", "shared/package.json": "{}"})
    root = tmp_path / "proj"
    assert ba._expand_globs(root, ["../shared", "../*", "packages/*"], "package.json") == ["packages/a"]


def test_malformed_container_and_workspace_files_do_not_break_detection(tmp_path):
    write(tmp_path, {"docker-compose.yml": "services:\n  - test\n",
                     ".devcontainer/devcontainer.json": '{"build": "Dockerfile", "customizations": []}',
                     "package.json": '{"workspaces": ["packages/*"]}',
                     "packages/a/package.json": '{"name": "a", "dependencies": ["left-pad"]}'})
    info = ba.detect_container(tmp_path)
    assert info is not None and info.source.startswith("devcontainer")
    assert ba.js_workspace_packages(tmp_path)["packages/a"]["deps"] == []


# --------------------------------------------------------------------------- #
# coverage.py, findings.py
# --------------------------------------------------------------------------- #

def test_malformed_istanbul_report_is_tolerated(tmp_path):
    report = tmp_path / "coverage-final.json"
    report.write_text(json.dumps({"a.js": {"path": "a.js", "statementMap": {"0": {"start": {"line": 1},
                                                                                  "end": {"line": 2}},
                                                                            "1": {"start": {}}},
                                           "s": {"0": 1, "1": 0}},
                                  "b.js": "not an entry"}))
    assert executed_and_missing("c8", report, tmp_path) == {"a.js": ({1, 2}, set())}
    report.write_text("[1, 2]")
    assert executed_and_missing("c8", report, tmp_path) == {}
    report.write_text("[]")
    assert executed_and_missing("coverage.py", report, tmp_path) == {}


def test_line_ranges():
    assert _ranges([7, 1, 2, 3, 3]) == "1-3, 7"
    assert _ranges([]) == ""


# --------------------------------------------------------------------------- #
# symbol_check.py (one ProjectModules per StaticChecker now)
# --------------------------------------------------------------------------- #

def test_project_modules_see_a_submodule_added_later(tmp_path):
    write(tmp_path, {"pkg/__init__.py": "", "pkg/old.py": "X = 1\n"})
    modules = ProjectModules(tmp_path)
    assert modules.info("pkg").submodules == {"old"}
    (tmp_path / "pkg" / "new.py").write_text("Y = 2\n")
    folder = tmp_path / "pkg"
    stamp = folder.stat().st_mtime_ns + 5_000_000_000              # coarse clocks: make the change visible
    os.utime(folder, ns=(stamp, stamp))
    assert modules.info("pkg").submodules == {"old", "new"}


def test_project_modules_see_an_edit_with_the_same_mtime(tmp_path):
    path = write(tmp_path, {"lib.py": "def a():\n    pass\n"}) / "lib.py"
    modules = ProjectModules(tmp_path)
    assert "a" in modules.info("lib").names
    stamp = path.stat().st_mtime_ns
    path.write_text("def a():\n    pass\n\n\ndef b():\n    pass\n")
    os.utime(path, ns=(stamp, stamp))                              # same mtime, different size
    assert "b" in modules.info("lib").names


# --------------------------------------------------------------------------- #
# session.py, app_check.py
# --------------------------------------------------------------------------- #

def test_original_copy_is_refused_when_the_install_check_cannot_run(tmp_path):
    root = write(tmp_path / "proj", {"calc.py": "def add(a, b):\n    return a + b\n"})

    async def broken_executor(command, cwd, timeout, env):
        raise OSError("sandbox unavailable")

    session = VerificationSession(root, python=sys.executable, store_dir=tmp_path / "store",
                                  work_dir=tmp_path / "work", executor=broken_executor)
    session._framework, session._framework_checked = fw.Framework("pytest", root, python=sys.executable), True
    copy, reason = asyncio.run(session._original_copy(TurnChanges(sources={"calc.py": "def add(a, b):\n    pass\n"})))
    assert copy is None and "not checked" in reason
    assert not (tmp_path / "work" / "original").exists()


def test_a_run_of_files_and_packages_covers_both_later(tmp_path):
    root = write(tmp_path / "proj", {"tests/test_a.py": "def test_a():\n    pass\n"})

    async def executor(command, cwd, timeout, env):
        return 0, ""

    session = VerificationSession(root, python=sys.executable, store_dir=tmp_path / "store",
                                  work_dir=tmp_path / "work", executor=executor)
    session._framework, session._framework_checked = fw.Framework("pytest", root, python=sys.executable), True
    record, _, _ = asyncio.run(session._run("impact", "impact", files=["tests/test_a.py"], packages=["core"]))
    assert record.selection == ["tests/test_a.py", "core"] and not record.full_suite
    assert session._fresh_record(["tests/test_a.py", "core"], False) is record   # the final phase reuses it


def test_app_log_is_read_from_its_tail(tmp_path, monkeypatch):
    log = tmp_path / "app.log"
    log.write_bytes(b"x" * 100_000 + b"\x1b[32mready on http://localhost:5173\x1b[0m\n")

    def no_whole_read(self):
        raise AssertionError("the whole log was read")

    monkeypatch.setattr(Path, "read_bytes", no_whole_read)
    app = RunningApp(process=None, log_path=log)                    # type: ignore[arg-type]
    text = app.log_text(limit=1000)
    assert text.endswith("ready on http://localhost:5173\n") and len(text) <= 1000
    assert RunningApp(process=None, log_path=tmp_path / "missing.log").log_text() == ""   # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# assist/api
# --------------------------------------------------------------------------- #

def test_go_module_version_matches_whole_path_segments(tmp_path, monkeypatch):
    (tmp_path / "go.mod").write_text("module example.com/me\n\nrequire (\n\tgithub.com/a/b v1.0.0\n"
                                     "\tgithub.com/a/bc v2.0.0\n)\n")
    monkeypatch.setattr(go_resolve.shutil, "which", lambda name: "/usr/bin/go")
    monkeypatch.setattr(go_resolve.subprocess, "run",
                        lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, "func New() *T\n", ""))
    name = ApiName("go", "github.com/a/bc.New", "github.com/a/bc")
    assert go_resolve.resolve_go(tmp_path, [name])["github.com/a/bc.New"].version == "v2.0.0"


def test_declared_types_outside_the_package_are_not_read(tmp_path):
    package = write(tmp_path, {"node_modules/evil/package.json": '{"types": "../../secret.d.ts"}',
                               "node_modules/evil/index.d.ts": "export declare function ok(): void;\n",
                               "secret.d.ts": "export declare const token: string;\n"}) / "node_modules" / "evil"
    assert dts_entries(tmp_path, "evil", "evil") == [package / "index.d.ts"]
