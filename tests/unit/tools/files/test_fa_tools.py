"""
Wave 2 (F-A): tool fixes.

  git_push scans the commits of the pushed branch for secrets also when it is not the checked-out one;
  edit_file / multi_edit / replace_symbol follow the computer-access rule of write_file;
  trace_execution asks when the sandbox does not isolate;
  speech.voice_python setting; one kernel per chat even with concurrent calls; read_file never loads a file larger
  than the read cap whole; xdotool with a timeout; calendar reminders validated before the event exists;
  inspect_file runs its parsers in the sandbox.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
from pathlib import Path

import pytest

from tests.unit.integrations.forge.test_git_forge import OPENAI, call, context_for, repo, run  # noqa: F401  (repo is a fixture)

PYTHON = sys.executable


def make_context(services, project_root=None, **extra):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project_root, **extra)


# --------------------------------------------------------------------------- #
# 4. git_push: secrets in a branch that is not checked out
# --------------------------------------------------------------------------- #

def test_push_of_another_branch_is_scanned_for_secrets(services, repo, tmp_path):  # noqa: F811
    context = context_for(services, repo)
    run(repo, "switch", "-q", "-c", "fix/2-keys")
    (repo / "keys.py").write_text(f'KEY = "{OPENAI}"\n')
    run(repo, "add", "keys.py")
    run(repo, "commit", "-qm", "chore: keys")
    run(repo, "switch", "-q", "main")                        # the pushed branch is NOT the current one
    blocked = call(services, "git_push", {"branch": "fix/2-keys"}, context)
    assert not blocked.ok and "PUSH BLOCKED" in blocked.output and OPENAI not in blocked.output
    assert run(tmp_path / "remote.git", "branch", "--list", "fix/2-keys") == ""


def test_branch_secret_hits_ignores_clean_branches(repo):  # noqa: F811
    from engine.tools.git.git import branch_secret_hits

    run(repo, "switch", "-q", "-c", "fix/3-clean")
    (repo / "app.py").write_text("def add(a, b):\n    return a + b\n")
    run(repo, "commit", "-qam", "fix: sum")
    run(repo, "switch", "-q", "main")
    assert branch_secret_hits(repo, "main", "fix/3-clean") == []


# --------------------------------------------------------------------------- #
# 6. Edit tools: computer access off -> only the chat folders and the open project
# --------------------------------------------------------------------------- #

def test_edit_tools_refuse_outside_writes_without_computer_access(services, tmp_path):
    from engine.tools.files.edit import EditFileTool, MultiEditTool
    from engine.tools.files.files import ReadFileTool
    from engine.tools.files.symbol_edit import ReplaceSymbolTool

    outside = tmp_path / "elsewhere" / "mod.py"
    outside.parent.mkdir()
    outside.write_text("def f():\n    return 1\n")
    context = make_context(services, computer_access=False)
    assert asyncio.run(ReadFileTool().run({"path": str(outside)}, context)).ok
    calls = [
        (EditFileTool(), {"path": str(outside), "old_text": "return 1", "new_text": "return 2"}),
        (MultiEditTool(), {"path": str(outside), "edits": [{"old_text": "return 1", "new_text": "return 2"}]}),
        (ReplaceSymbolTool(), {"path": str(outside), "symbol": "f", "new_code": "def f():\n    return 2\n"}),
    ]
    for tool, arguments in calls:
        result = asyncio.run(tool.run(arguments, context))
        assert not result.ok and "computer access disabled" in result.output, tool.name
    assert outside.read_text() == "def f():\n    return 1\n"
    inside = context.workspace / "mine.py"                   # the working folder stays editable
    inside.write_text("x = 1\n")
    assert asyncio.run(ReadFileTool().run({"path": str(inside)}, context)).ok
    assert asyncio.run(EditFileTool().run({"path": str(inside), "old_text": "x = 1", "new_text": "x = 2"}, context)).ok


# --------------------------------------------------------------------------- #
# 7. trace_execution: not isolated -> explicit confirmation
# --------------------------------------------------------------------------- #

def test_trace_execution_asks_when_the_sandbox_does_not_isolate(services):
    from engine.tools.code.trace import TraceExecutionTool

    context = make_context(services)
    services.settings.agent.sandbox = "off"
    tool = TraceExecutionTool()
    assert tool.requires_confirmation({"target": "tests/test_x.py::test_a"}, context)


# --------------------------------------------------------------------------- #
# 8. speech.voice_python
# --------------------------------------------------------------------------- #

def test_voice_python_is_a_setting(services, tmp_path, monkeypatch):
    from engine.tools.media import voices as voice_tools

    assert services.settings.speech.voice_python == ""                # documented default: the carlegid_voice env
    assert voice_tools.voice_python(services.settings) == voice_tools.VOICE_PYTHON
    monkeypatch.setattr(voice_tools, "VOICE_PYTHON", tmp_path / "missing" / "python")
    fake = tmp_path / "env" / "bin" / "python"
    fake.parent.mkdir(parents=True)
    fake.write_text("")
    services.settings.speech.voice_python = str(fake)
    assert voice_tools.voice_python(services.settings) == fake
    context = make_context(services)
    result = asyncio.run(voice_tools.SpeakWithVoiceTool().run({"text": "ciao", "voice": "nobody"}, context))
    assert not result.ok and "voice not found" in result.output          # the configured interpreter was found


# --------------------------------------------------------------------------- #
# 9. One kernel per chat, also with concurrent first calls
# --------------------------------------------------------------------------- #

def test_concurrent_first_calls_start_one_kernel(tmp_path):
    from engine.tools.code.python_session import KernelManager

    manager = KernelManager()
    started = []
    original = manager._start

    async def counting(*args, **kwargs):
        await asyncio.sleep(0.05)                            # widen the window between the check and the start
        kernel = await original(*args, **kwargs)
        started.append(kernel.process.pid)
        return kernel

    manager._start = counting

    async def scenario():
        first = manager.execute("c", "a = 1", Path(PYTHON), tmp_path, 60, "off")
        second = manager.execute("c", "b = 2", Path(PYTHON), tmp_path, 60, "off")
        replies = await asyncio.gather(first, second)
        both = await manager.execute("c", "a + b", Path(PYTHON), tmp_path, 60, "off")
        await manager.shutdown()
        return replies, both

    replies, both = asyncio.run(scenario())
    assert all(reply["ok"] for reply in replies) and both["result"] == "3"
    assert len(started) == 1


# --------------------------------------------------------------------------- #
# 10. read_file: a file larger than the cap is not read whole
# --------------------------------------------------------------------------- #

def test_read_file_does_not_load_a_large_file_whole(services, tmp_path, monkeypatch):
    from engine.tools.files.files import ReadFileTool

    big = tmp_path / "big.log"
    big.write_bytes(b"".join(f"line {n}\n".encode() for n in range(1, 200_001)))
    original = Path.read_bytes

    def guarded(self):
        if self == big:
            raise AssertionError("the whole file was read into memory")
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", guarded)
    context = make_context(services)
    result = asyncio.run(ReadFileTool().run({"path": str(big), "start_line": 100, "max_lines": 3}, context))
    assert result.ok, result.output
    assert "  100  line 100" in result.output and "  102  line 102" in result.output
    assert "[lines 100-102 of 200000]" in result.output
    assert services.file_reads.problem_before_edit(context.conversation_id, big) is None    # the read was recorded


# --------------------------------------------------------------------------- #
# 11. xdotool never hangs
# --------------------------------------------------------------------------- #

def test_xdotool_has_a_timeout(tmp_path, monkeypatch):
    from engine.tools.desktop import control as desktop_tools

    fake = tmp_path / "bin" / "xdotool"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\nsleep 30\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    code, output = asyncio.run(asyncio.wait_for(desktop_tools.run_xdotool("key", "a", timeout_s=0.5), 10))
    assert code != 0 and "did not finish" in output


# --------------------------------------------------------------------------- #
# 12. calendar_add_event: the reminder is validated before the event is created
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("minutes", ["soon", -5, 10**12, 1.5, True])
def test_invalid_reminder_creates_no_event(services, minutes):
    from engine.tools.personal.calendar import CalendarAddEventTool

    added = []

    class FakeCalendar:
        async def add_event_async(self, *args, **kwargs):
            added.append(args)
            return {"id": "e1", "title": "Dentist", "start_at": "2030-01-01T10:00", "location": ""}

    context = make_context(services)
    original = services.calendar
    services.calendar = FakeCalendar()
    try:
        result = asyncio.run(CalendarAddEventTool().run(
            {"title": "Dentist", "start": "2030-01-01T10:00", "remind_minutes_before": minutes}, context))
    finally:
        services.calendar = original
    assert not result.ok and "remind_minutes_before" in result.output and not added


# --------------------------------------------------------------------------- #
# 13. inspect_file: the parsers run in the sandbox
# --------------------------------------------------------------------------- #

def test_inspect_file_runs_in_the_sandbox(services, tmp_path, monkeypatch):
    from engine.tools.files import inspect as archive_tools
    from engine.sandbox import core as sandbox

    data = tmp_path / "outside" / "table.csv"
    data.parent.mkdir()
    data.write_text("a,b\n1,2\n")
    plans = []
    original = sandbox.run_sandboxed

    async def capturing(plan, command, *args, **kwargs):
        plans.append(plan)
        return await original(plan, command, *args, **kwargs)

    monkeypatch.setattr(sandbox.runner, "run_sandboxed", capturing)
    services.settings.agent.sandbox = "task"
    context = make_context(services)
    result = asyncio.run(archive_tools.InspectFileTool().run({"path": str(data)}, context))
    assert plans and plans[0].network is False and str(data) in plans[0].readable
    if sandbox.bwrap_works() and shutil.which("bwrap"):
        assert plans[0].isolated
    assert result.ok, result.output
