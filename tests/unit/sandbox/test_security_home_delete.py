"""
Decision D8: an approved delete of an entry directly in HOME binds only that entry, never the whole HOME
(engine/sandbox/core.py call_sandbox + complete_home_deletes), with the real sandbox plan builder and, where
bubblewrap works, a real sandboxed run.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.sandbox import core as sb

needs_bwrap = pytest.mark.skipif(not sb.bwrap_works(), reason="bubblewrap cannot create namespaces here")
PYTHON = sys.executable


@pytest.fixture()
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_rsa").write_text("SECRET-KEY")
    (home / "old.txt").write_text("to delete")
    (home / "keep.txt").write_text("keep me")
    (home / "olddir").mkdir()
    (home / "olddir" / "a.txt").write_text("a")
    (home / "Documents").mkdir()
    (home / "Documents" / "notes.txt").write_text("notes")
    monkeypatch.setenv("HOME", str(home))
    return home


def _context(services, tmp_path, approval):
    from engine.tools.framework.base import ToolContext

    project = tmp_path / "proj"
    project.mkdir(exist_ok=True)
    services.settings.agent.sandbox = "task"
    services.permissions.take_approval = lambda *args: approval
    conversation_id = services.conversations.create_conversation()["id"]

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit,
                       project_root=project)


def _binds(arguments: list[str]) -> list[str]:
    return [arguments[i + 1] for i, a in enumerate(arguments) if a == "--bind"]


def test_delete_in_home_binds_only_the_entry(services, tmp_path, fake_home, monkeypatch):
    monkeypatch.setattr(sb.detection, "bwrap_path", lambda: "/usr/bin/bwrap")
    monkeypatch.setattr(sb.detection, "bwrap_works", lambda: True)
    home = Path(os.path.realpath(fake_home))
    context = _context(services, tmp_path, SimpleNamespace(impact=None))
    opened = sb.call_sandbox(context, "run_shell", {"command": f"rm {home}/old.txt"})
    assert opened.writable == [home / "old.txt"] and opened.home_entries == [home / "old.txt"]
    plan = sb.plan_for(context, purpose=sb.PURPOSE_SHELL, writable=opened.writable, cwd=context.project_root)
    binds = _binds(plan.prefix)
    assert str(home) not in binds                                  # never the whole HOME
    assert str(home / "old.txt") in binds
    # A folder directly in HOME: the folder itself, not HOME
    folder = sb.call_sandbox(context, "run_shell", {"command": f"rm -rf {home}/olddir"})
    assert folder.writable == [home / "olddir"] and home not in folder.writable
    # Deeper deletes keep binding their folder (unchanged)
    deeper = sb.call_sandbox(context, "run_shell", {"command": f"rm {home}/Documents/notes.txt"})
    assert deeper.writable == [home / "Documents"] and deeper.home_entries == []


def test_complete_home_deletes_only_what_the_command_named(tmp_path, fake_home):
    home = Path(os.path.realpath(fake_home))
    opened = sb.CallSandbox(writable=[home / "old.txt"], home_entries=[home / "old.txt"])
    isolated = SimpleNamespace(isolated=True)
    # The command never mentioned it: left alone
    assert sb.complete_home_deletes(opened, "nothing here", isolated) == ""
    assert (home / "old.txt").exists()
    # Not isolated (no bubblewrap / host plan): the command deleted it itself, nothing is done here
    assert sb.complete_home_deletes(opened, f"rm: cannot remove '{home}/old.txt'", SimpleNamespace(isolated=False)) == ""
    assert (home / "old.txt").exists()
    note = sb.complete_home_deletes(opened, f"rm: cannot remove '{home}/old.txt': Device or resource busy", isolated)
    assert "completed by CarlEgid" in note and not (home / "old.txt").exists()
    assert (home / "keep.txt").exists()


@needs_bwrap
def test_real_sandbox_run_deletes_the_entry_and_nothing_else(services, tmp_path, fake_home):
    home = Path(os.path.realpath(fake_home))
    context = _context(services, tmp_path, SimpleNamespace(impact=None))
    command = f"rm {home}/old.txt; rm -rf {home}/olddir; cat {home}/keep.txt; ls -a $HOME"
    opened = sb.call_sandbox(context, "run_shell", {"command": command})
    assert home not in opened.writable
    plan = sb.plan_for(context, purpose=sb.PURPOSE_SHELL, writable=opened.writable, cwd=context.project_root)
    # As run_shell does after the user's explicit destructive confirmation (deletion guard): the confirmed paths are
    # approved, and the tool's own snapshot step marks the plan (run_sandboxed does not check it again)
    from engine.security.guards.deletion_net import Approved
    plan.net_done, plan.net_approved = True, Approved(paths=[home / "old.txt", home / "olddir"])

    async def scenario():
        return await sb.run_sandboxed(plan, command, context.project_root, 30)

    run = asyncio.run(scenario())
    assert "keep me" not in run.output                             # the rest of HOME stays hidden
    note = sb.complete_home_deletes(opened, run.output, plan)
    assert not (home / "old.txt").exists() and not (home / "olddir").exists()
    assert "completed by CarlEgid" in note
    assert (home / "keep.txt").read_text() == "keep me" and (home / ".ssh" / "id_rsa").exists()
    assert ".ssh" not in run.output                                # only the approved entries were visible


@needs_bwrap
def test_run_shell_tool_completes_the_approved_delete(services, tmp_path, fake_home):
    from engine.tools.code.execution import RunShellTool

    home = Path(os.path.realpath(fake_home))
    context = _context(services, tmp_path, SimpleNamespace(impact=None))

    async def confirmed(*args, **kwargs):
        return "confirmed"

    services.permissions.confirm_destructive = confirmed           # the user confirmed the destructive dialog
    result = asyncio.run(RunShellTool().run({"command": f"rm {home}/old.txt"}, context))
    assert not (home / "old.txt").exists() and (home / "keep.txt").exists()
    assert "completed by CarlEgid" in result.output
