"""
Review R5 (engine/coding/*.py): regression tests for the defects found in the line-by-line review.

  - review_on_demand: git runs without executing the repository's own configuration (fsmonitor / external diff)
  - shell_sessions: close_idle never kills a shell whose command is still running
  - test_runner: node --test counts come from the summary lines, not from the first "ok 1 - name"
  - agentless: the applied patch keeps the CRLF line endings of the file
  - code_map: the legacy repo map survives a file deleted since the cached listing
  - environment: `poetry env info -p` runs in the project folder
  - ripple: the judged doc items respect the per-kind cap
  - project: ignored folders (node_modules) do not use up the language scan budget
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest


# --------------------------------------------------------------------------- #
# review_on_demand
# --------------------------------------------------------------------------- #

@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_review_diff_does_not_run_the_repository_config(tmp_path):
    from engine.coding.strategies.review_on_demand import working_tree_diff

    repo = tmp_path / "repo"
    repo.mkdir()
    marker = tmp_path / "pwned"
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, env=env)
    (repo / "a.txt").write_text("one\n")
    subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True, env=env)
    hook = tmp_path / "evil.sh"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    # A downloaded repository naming programs git starts by itself
    subprocess.run(["git", "config", "diff.external", str(hook)], cwd=repo, check=True)
    subprocess.run(["git", "config", "core.fsmonitor", str(hook)], cwd=repo, check=True)
    (repo / "a.txt").write_text("two\n")

    diff = working_tree_diff(repo, 10_000)

    assert not marker.exists()
    assert "+two" in diff


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_review_diff_survives_a_latin1_file(tmp_path):
    # review 2026-10-29: strict decoding raised UnicodeDecodeError (a 500) on a non-UTF-8 file in the diff
    from engine.coding.strategies.review_targets import _show
    from engine.coding.strategies.review_on_demand import working_tree_diff

    repo = tmp_path / "repo"
    repo.mkdir()
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, env=env)
    (repo / "a.txt").write_bytes("caf\xe9\n".encode("latin-1"))
    subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True, env=env)
    (repo / "a.txt").write_bytes("cr\xe8me\n".encode("latin-1"))

    assert "+cr" in working_tree_diff(repo, 10_000)
    assert _show(repo, "HEAD", "a.txt") is None                       # undecodable: treated as binary


# --------------------------------------------------------------------------- #
# shell_sessions
# --------------------------------------------------------------------------- #

def test_close_idle_keeps_a_shell_whose_command_is_running(tmp_path):
    from engine.coding.workspace import shell_sessions as S

    async def scenario():
        manager = S.ShellSessionManager()
        session = await manager.session("chat", tmp_path)
        try:
            async with session.lock:                        # a command in progress (started long ago)
                session.last_used = time.time() - S.IDLE_TIMEOUT_S - 10
                await manager.close_idle()
                assert session.alive and manager.current("chat") is session
            await manager.close_idle()                      # idle and not busy: closed
            assert manager.current("chat") is None
        finally:
            await manager.shutdown()

    asyncio.run(scenario())


# --------------------------------------------------------------------------- #
# test_runner
# --------------------------------------------------------------------------- #

NODE_TAP = """TAP version 13
# Subtest: t0
ok 1 - t0
# Subtest: t1
ok 2 - t1
# Subtest: t2
ok 3 - t2
# Subtest: bad
not ok 4 - bad
  ---
  error: 'x'
  ...
1..4
# tests 4
# suites 0
# pass 3
# fail 1
# cancelled 0
"""

NODE_SPEC = """✔ t0 (0.3ms)
✔ t1 (0.1ms)
✖ bad (0.5ms)
ℹ tests 3
ℹ suites 0
ℹ pass 2
ℹ fail 1
"""


def test_node_test_counts_come_from_the_summary():
    from engine.coding.strategies.test_runner import summarize_output

    tap = summarize_output("node", 1, NODE_TAP)
    assert (tap.passed, tap.failed) == (3, 1)
    spec = summarize_output("node", 1, NODE_SPEC)
    assert (spec.passed, spec.failed) == (2, 1)
    mocha = summarize_output("npm", 0, "  5 passing (12ms)\n")
    assert (mocha.passed, mocha.failed) == (5, 0)


# --------------------------------------------------------------------------- #
# agentless
# --------------------------------------------------------------------------- #

def test_agentless_apply_keeps_crlf(tmp_path):
    from engine.coding.strategies import agentless as A

    root = tmp_path / "project"
    root.mkdir()
    (root / "calc.py").write_bytes(b"def add(a, b):\r\n    return a - b\r\n\r\n\r\ndef mul(a, b):\r\n    return a * b\r\n")
    contents = {"calc.py": (root / "calc.py").read_text(encoding="utf-8")}       # as code_context reads it
    changed, problem = A.apply_blocks(contents, A.parse_blocks(
        "calc.py\n<<<<<<< SEARCH\n    return a - b\n=======\n    return a + b\n>>>>>>> REPLACE\n"))
    assert not problem
    context = SimpleNamespace(project_root=root, workspace=tmp_path / "ws", conversation_id="c",
                              services=SimpleNamespace(checkpoints=None, file_reads=None, settings=None))
    loop = SimpleNamespace(_ctx=context, _services=context.services, modified_files=[], tests_after_last_edit=True)
    A._apply(loop, A.Candidate(1, 0.0, "", files=changed))
    assert (root / "calc.py").read_bytes() == (
        b"def add(a, b):\r\n    return a + b\r\n\r\n\r\ndef mul(a, b):\r\n    return a * b\r\n")


# --------------------------------------------------------------------------- #
# code_map
# --------------------------------------------------------------------------- #

def test_repo_map_survives_a_deleted_file(tmp_path, monkeypatch):
    from engine.coding.analysis import code_map

    monkeypatch.setattr(code_map, "_indexed_repo_map", lambda *args, **kwargs: None)
    (tmp_path / "keep.py").write_text("def kept():\n    pass\n")
    (tmp_path / "gone.py").write_text("def gone():\n    pass\n")
    assert "gone.py" in code_map.repo_map(tmp_path, "where is kept")
    (tmp_path / "gone.py").unlink()                        # the listing stays cached for MAP_CACHE_S
    assert "keep.py" in code_map.repo_map(tmp_path, "where is kept")


# --------------------------------------------------------------------------- #
# environment
# --------------------------------------------------------------------------- #

def test_poetry_env_is_asked_in_the_project_folder(tmp_path, monkeypatch):
    from engine.coding.workspace import environment as E

    tools = tmp_path / "bin"
    tools.mkdir()
    poetry = tools / "poetry"
    poetry.write_text('#!/bin/sh\necho "$PWD/fakeenv"\n')        # the env of the folder it runs in
    poetry.chmod(0o755)
    root = tmp_path / "project"
    (root / "fakeenv" / "bin").mkdir(parents=True)
    python = root / "fakeenv" / "bin" / "python"
    python.write_text("#!/bin/sh\necho '{\"version\": \"3.11.2\", \"packages\": {}}'\n")
    python.chmod(0o755)
    (root / "pyproject.toml").write_text("[tool.poetry]\nname = 'x'\n")
    (root / "poetry.lock").write_text("")
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ.get('PATH', '')}")
    facts = E.EnvironmentFacts(str(root))
    E._python(root.resolve(), sys.executable, facts)
    assert "poetry venv" in facts.runtimes["Python"]
    assert facts.versions["python"] == (3, 11, 2)


# --------------------------------------------------------------------------- #
# ripple
# --------------------------------------------------------------------------- #

def test_judged_doc_items_respect_the_cap(tmp_path, monkeypatch):
    from engine.coding.analysis import ripple as R

    existing = [R.RippleItem(R.DOCS, f"name{i}", f"doc {i}", ["README.md"]) for i in range(R.MAX_ITEMS_PER_KIND - 1)]
    judged = [R.RippleItem(R.DOCS, f"word{i}", f"judged {i}", ["README.md"]) for i in range(5)]

    def detect(root, changes, ambiguous):
        ambiguous.extend((item, "a line") for item in judged)
        return R.RippleReport(items=list(existing), checked=[R.DOCS])

    monkeypatch.setattr(R.turn, "changes_of_turn", lambda context: (tmp_path, [R.FileChange("a.py", "x", "y")]))
    monkeypatch.setattr(R.turn, "ripple_enabled", lambda *args: True)
    monkeypatch.setattr(R.turn, "detect_ripple", detect)

    async def ask(prompt):
        return "\n".join(f"{i}: YES" for i in range(1, 9))

    context = SimpleNamespace(services=SimpleNamespace(settings=None), conversation_id="c")
    report = asyncio.run(R.ripple_for_turn(context, ask))
    assert len([item for item in report.items if item.kind == R.DOCS]) == R.MAX_ITEMS_PER_KIND


# --------------------------------------------------------------------------- #
# project
# --------------------------------------------------------------------------- #

def test_project_profile_skips_ignored_folders_before_the_budget(tmp_path, monkeypatch):
    from engine.coding.workspace import project

    modules = tmp_path / "node_modules" / "pkg"
    modules.mkdir(parents=True)
    for number in range(20050):                             # more entries than the scan budget
        (modules / f"f{number}.js").touch()
    for number in range(20):                                # walked before or after node_modules, any depth
        package = tmp_path / f"src{number}" / "app" / "core"
        package.mkdir(parents=True)
        (package / "main.py").write_text("print('hi')\n")
    monkeypatch.setattr("engine.coding.strategies.test_runner.plan_tests", lambda *args, **kwargs: None)
    assert "- Languages: Python" in project.project_profile(tmp_path)


# --------------------------------------------------------------------------- #
# light-level review checklist
# --------------------------------------------------------------------------- #

def test_light_review_checklist_asks_about_debug_leftovers_and_duplicated_helpers():
    from engine.coding.strategies import code_verifier

    for prompt in (code_verifier.IN_CONTEXT_REVIEW_PROMPT, code_verifier.REVIEW_PROMPT):
        assert "- is there leftover debug code, TODO or instrumentation (print, breakpoints, timing, commented-out code)?" in prompt
        assert "- does a new helper duplicate a function that already exists in the project?" in prompt
    text = code_verifier.IN_CONTEXT_REVIEW_PROMPT.format(diff="+x = 1")
    assert "+x = 1" in text and '{"ok": true|false, "problems": ["..."]}' in text


def _junit(tmp_path, cases: str):
    report = tmp_path / "junit.xml"
    report.write_text(f"<testsuites><testsuite>{cases}</testsuite></testsuites>", encoding="utf-8")
    return report


def test_failures_are_named_as_valid_targets_and_one_error_shows_once(tmp_path):
    """G48: `test_tags::x` was no run_tests target. G36: task 05 printed one TypeError 7 times, each message twice."""
    from engine.coding.strategies.test_runner import format_summary, summarize_junit

    error = '<failure message="TypeError: boom()">E   TypeError: boom()\ntests/test_tags.py:{line}: TypeError</failure>'
    cases = "".join(f'<testcase classname="tests.test_tags" file="tests/test_tags.py" name="test_{i}">'
                    f"{error.format(line=i)}</testcase>" for i in range(3))
    cases += ('<testcase classname="tests.test_tags" file="tests/test_tags.py" name="test_other">'
              '<failure message="assert 1 == 2">E   assert 1 == 2</failure></testcase>')
    summary = summarize_junit(_junit(tmp_path, cases), tmp_path)
    text = format_summary(summary)
    assert "[1] tests/test_tags.py::test_0\n[2] tests/test_tags.py::test_1\n[3] tests/test_tags.py::test_2\n" in text
    assert "[4] tests/test_tags.py::test_other" in text
    assert text.count("TypeError: boom()") == 1 and summary.failed == 4 and "Command:" not in text


def test_more_errors_than_the_limit_are_counted_by_failures(tmp_path):
    from engine.coding.strategies.test_runner import MAX_FAILURES_SHOWN, TestSummary, format_summary

    failures = [f"test_{i}\nE   error {i}" for i in range(MAX_FAILURES_SHOWN + 2)]
    text = format_summary(TestSummary("pytest", failed=len(failures), failures=failures))
    assert text.endswith("... and 2 more failures")


def test_java_without_a_build_file_gets_java_advice(tmp_path):
    """G44: tasks 29-30 were told to create test_module.py with pytest."""
    from engine.coding.strategies.test_runner import no_tests_advice

    assert "pytest" in no_tests_advice(tmp_path)
    (tmp_path / "src" / "main").mkdir(parents=True)
    (tmp_path / "src" / "main" / "App.java").write_text("class App {}\n")
    assert "javac" in no_tests_advice(tmp_path)
