"""
run_tests re-run cache (engine/tools/code/test_rerun_cache.py, agent.test_rerun_cache; coding review 2026-10-12 item 4c /
R2 item 7): the tree fingerprint, the same command with nothing changed served from the cache with one line and no new
sandbox run, a real run after any change, forgetting at a new turn, and the setting off = every run real.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from engine.tools.code import test_rerun_cache as rc


def write(path: Path, text: str, mtime_step: int = 0) -> None:
    path.write_text(text, encoding="utf-8")
    if mtime_step:                               # coarse clocks: make the change visible to the fingerprint
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + mtime_step * 1_000_000_000))


def test_fingerprint_follows_the_files_and_skips_caches(tmp_path):
    write(tmp_path / "a.py", "x = 1\n")
    (tmp_path / "pkg").mkdir()
    write(tmp_path / "pkg" / "b.py", "y = 2\n")
    first = rc.fingerprint(tmp_path)
    assert first and first == rc.fingerprint(tmp_path)                     # deterministic
    (tmp_path / "__pycache__").mkdir()
    write(tmp_path / "__pycache__" / "a.cpython-312.pyc", "bytes")
    (tmp_path / ".pytest_cache").mkdir()
    write(tmp_path / ".pytest_cache" / "v", "x")
    write(tmp_path / "run.log", "noise")
    assert rc.fingerprint(tmp_path) == first                                # caches and logs do not count
    write(tmp_path / "pkg" / "b.py", "y = 3\n", mtime_step=1)
    second = rc.fingerprint(tmp_path)
    assert second != first                                                  # an edit changes it
    write(tmp_path / "c.py", "")
    assert rc.fingerprint(tmp_path) != second                               # a new file changes it
    assert rc.fingerprint(tmp_path, max_files=2) is None                    # too large to fingerprint: no caching
    assert rc.fingerprint(tmp_path / "missing") is None


def test_store_lookup_forget(tmp_path):
    write(tmp_path / "a.py", "x = 1\n")
    rc.store("chat-1", ("root", ("pytest",), ""), tmp_path, "1 passed", True)
    hit = rc.lookup("chat-1", ("root", ("pytest",), ""), tmp_path)
    assert hit is not None and hit.output == "1 passed" and hit.ok
    assert rc.lookup("chat-1", ("root", ("pytest", "-x"), ""), tmp_path) is None     # another command
    assert rc.lookup("chat-2", ("root", ("pytest",), ""), tmp_path) is None          # another chat
    write(tmp_path / "a.py", "x = 2\n", mtime_step=1)
    assert rc.lookup("chat-1", ("root", ("pytest",), ""), tmp_path) is None          # a change: a real run
    rc.store("chat-1", ("root", ("pytest",), ""), tmp_path, "1 failed", False)
    assert rc.lookup("chat-1", ("root", ("pytest",), ""), tmp_path).ok is False
    rc.forget("chat-1")
    assert rc.lookup("chat-1", ("root", ("pytest",), ""), tmp_path) is None


def make_project(root: Path) -> None:
    write(root / "calc.py", "def somma(a, b):\n    return a - b\n")
    write(root / "test_calc.py", "from calc import somma\n\n\ndef test_somma():\n    assert somma(2, 3) == 5\n")


def test_run_tests_serves_the_cache_until_something_changes(services, tmp_path, monkeypatch):
    services.settings.agent.coding_compact_results = False
    from engine.tools.code import tests as tests_module
    from engine.tools.code.tests import RunTestsTool
    from tests.unit.tools.files.test_coding_tools import make_context

    services.settings.agent.python_executable = Path(sys.executable)
    project = tmp_path / "proj"                       # tmp_path itself holds CarlEgid's data dir in the test fixture
    project.mkdir()
    make_project(project)
    context = make_context(services, project_root=project)
    runs = []
    real = tests_module.run_sandboxed

    async def counting(*args, **kwargs):
        runs.append(args[1])
        return await real(*args, **kwargs)

    monkeypatch.setattr(tests_module, "run_sandboxed", counting)
    first = asyncio.run(RunTestsTool().run({}, context))
    assert not first.ok and "1 failed" in first.output and len(runs) == 1
    again = asyncio.run(RunTestsTool().run({}, context))
    assert len(runs) == 1                                                   # not run again
    assert not again.ok and again.output.endswith(rc.POINTER_LINE) and "Command:" not in again.output
    assert first.output.splitlines()[0] in again.output and "test_somma" in again.output    # counts and names stay
    assert getattr(again, "test_record", None) is None                      # no new evidence: the previous run stands
    third = asyncio.run(RunTestsTool().run({}, context))                    # a trim may have taken it: the whole text
    assert len(runs) == 1 and third.output.startswith(first.output) and third.output.endswith(rc.UNCHANGED_LINE)
    targeted = asyncio.run(RunTestsTool().run({"target": "test_calc.py::test_somma"}, context))
    assert len(runs) == 2 and rc.POINTER_LINE not in targeted.output       # another target: a real run
    write(project / "calc.py", "def somma(a, b):\n    return a + b\n", mtime_step=1)
    fixed = asyncio.run(RunTestsTool().run({"target": "test_calc.py::test_somma"}, context))
    assert fixed.ok and len(runs) == 3 and rc.POINTER_LINE not in fixed.output     # a change: a real run
    assert asyncio.run(RunTestsTool().run({"target": "test_calc.py::test_somma"}, context)).output.endswith(rc.POINTER_LINE)
    assert len(runs) == 3
    rc.forget(context.conversation_id)                                      # a new turn (AgentLoop.__init__ does this)
    asyncio.run(RunTestsTool().run({"target": "test_calc.py::test_somma"}, context))
    assert len(runs) == 4
    services.settings.agent.test_rerun_cache = False                        # off: every run is real, no line
    for _ in range(2):
        result = asyncio.run(RunTestsTool().run({"target": "test_calc.py::test_somma"}, context))
        assert rc.UNCHANGED_LINE not in result.output and result.test_record is not None
    assert len(runs) == 6


def test_the_pointer_reads_back_as_the_same_run():
    """The review layer reads run_tests outputs: a pointer must give the same counts, failures and scope."""
    from engine.agents.review import evidence_port

    full = ("Tests (pytest): THERE ARE FAILURES - 3 passed, 1 failed, 0 errors, 0 skipped\nCommand: python -m pytest\n\n"
            "[1] test_tags::test_x\nE   assert 1 == 2\nTarget: tests/test_tags.py")
    pointer = rc.repeat_output(rc.CachedRun(("k",), "f", full, False, 0.0))
    same, real = evidence_port.parse_test_output(pointer), evidence_port.parse_test_output(full)
    assert (same.failed, same.failing, same.full_suite) == (real.failed, real.failing, real.full_suite)
    assert "assert 1 == 2" not in pointer


def test_the_automatic_tests_note_says_the_result_is_current():
    """G11: the v2 model reran 28 times what the [Automatic tests after your edits] note had just reported."""
    from engine.coding.verification.evidence import RunRecord
    from engine.coding.verification.session_report import VerificationReport

    record = RunRecord(kind="test", source="impact", command="pytest", framework="pytest", exit_code=0, passed=["a"])
    assert "ran on the current files" in VerificationReport("impact", records=[record]).note_for_model()
    assert "ran on the current files" not in VerificationReport("final", records=[record]).note_for_model()


def test_a_test_written_in_the_chat_folder_runs_with_the_project_on_its_path(services, tmp_path):
    """G14: task 03 wrote 5 test files in the chat folder, then 12 runner scripts of 2.3 KB to run them."""
    from engine.tools.code.tests import RunTestsTool
    from tests.unit.tools.files.test_coding_tools import make_context

    services.settings.agent.python_executable = Path(sys.executable)
    project = tmp_path / "proj"
    project.mkdir()
    write(project / "calc.py", "def somma(a, b):\n    return a + b\n")          # no test of its own: nothing to detect
    context = make_context(services, project_root=project)
    probe = context.workspace / "scratch" / "test_probe.py"
    probe.parent.mkdir(parents=True, exist_ok=True)
    write(probe, "from calc import somma\n\n\ndef test_somma():\n    assert somma(2, 3) == 5\n")
    for target in ("scratch/test_probe.py", "$CARLEGID_SCRATCH/test_probe.py", str(probe),
                   "scratch/test_probe.py::test_somma"):
        rc.forget(context.conversation_id)
        result = asyncio.run(RunTestsTool().run({"target": target}, context))
        assert result.ok and "1 passed" in result.output, result.output
    write(probe, "def test_somma():\n    assert False\n", mtime_step=1)      # outside the fingerprint: still a real run
    assert not asyncio.run(RunTestsTool().run({"target": "scratch/test_probe.py::test_somma"}, context)).ok


def test_a_project_target_is_left_alone(services, tmp_path):
    from engine.tools.code.tests import chat_test_target
    from tests.unit.tools.files.test_coding_tools import make_context

    project = tmp_path / "proj"
    (project / "tests").mkdir(parents=True)
    write(project / "tests" / "test_a.py", "")
    context = make_context(services, project_root=project)
    (context.workspace / "tests").mkdir(parents=True)
    write(context.workspace / "tests" / "test_a.py", "")
    assert chat_test_target("tests/test_a.py::test_x", project, context) == "tests/test_a.py::test_x"
    assert chat_test_target("no/such.py", project, context) == "no/such.py"
    assert chat_test_target("", project, context) == ""


def test_write_file_in_the_chat_folder_says_how_to_run_it(services, tmp_path):
    from engine.coding.workspace.scratch import run_hint
    from tests.unit.tools.files.test_coding_tools import make_context

    project = tmp_path / "proj"
    project.mkdir()
    context = make_context(services, project_root=project)
    scratch = context.workspace / "scratch"
    assert "run_tests target=scratch/test_a.py" in run_hint(scratch / "test_a.py", context)
    assert "run_python path=scratch/probe.py" in run_hint(scratch / "probe.py", context)
    assert run_hint(project / "test_a.py", context) == "" and run_hint(scratch / "notes.md", context) == ""
    assert run_hint(scratch / "test_a.py", make_context(services)) == ""


def test_the_owners_command_runs_when_no_framework_is_recognized(services, tmp_path):
    """G44: agent.verification_command is what run_tests falls back on before giving advice."""
    from engine.tools.code.tests import RunTestsTool
    from tests.unit.tools.files.test_coding_tools import make_context

    project = tmp_path / "proj"
    project.mkdir()
    context = make_context(services, project_root=project)
    assert "no tests recognized" in asyncio.run(RunTestsTool().run({}, context)).output
    services.settings.agent.verification_command = "exit 3"
    result = asyncio.run(RunTestsTool().run({}, context))
    assert not result.ok and "Tests (command): THERE ARE FAILURES" in result.output


def test_a_repeated_red_result_does_not_list_the_failures_again():
    red = "Tests (pytest): THERE ARE FAILURES\nCommand: pytest\n\n[1] t::a\nE boom"
    pointer = rc.repeat_output(rc.CachedRun(("k",), "f", red, False, 0.0))
    assert "boom" not in pointer and "[1] t::a" in pointer and pointer.endswith(rc.POINTER_LINE)
