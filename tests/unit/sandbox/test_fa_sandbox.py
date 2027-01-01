"""
Wave 2 (F-A): an approved write to one existing file binds that FILE read-write, not its whole folder; a file still
to create binds its folder, never HOME itself (the file is created first and bound alone).
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.sandbox import core as sb

needs_bwrap = pytest.mark.skipif(not sb.bwrap_works(), reason="bubblewrap cannot create namespaces here")


def tool_context(services):
    from engine.tools.framework.base import ToolContext

    async def ignore(event):
        pass

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=ignore,
                       restricted=False, computer_access=True)


def approve(services, monkeypatch, command: str, cwd: Path):
    from engine.security.permissions.impact import shell_impact

    impact = shell_impact(command, cwd)
    monkeypatch.setattr(services.permissions, "take_approval", lambda *args: SimpleNamespace(impact=impact))
    return impact


def test_existing_file_is_bound_alone(services, tmp_path, monkeypatch):
    folder = tmp_path / "outside"
    folder.mkdir()
    target = folder / "notes.txt"
    target.write_text("old\n")
    context = tool_context(services)
    approve(services, monkeypatch, f"echo new > {target}", tmp_path)
    opened = sb.call_sandbox(context, "run_shell", {"command": f"echo new > {target}"})
    assert opened.writable == [target]


def test_new_file_binds_its_folder_but_never_home(services, tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "docs").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    context = tool_context(services)
    in_folder = home / "docs" / "new.txt"
    approve(services, monkeypatch, f"echo x > {in_folder}", tmp_path)
    assert sb.call_sandbox(context, "run_shell", {"command": "a"}).writable == [home / "docs"]
    in_home = home / "created.txt"
    approve(services, monkeypatch, f"echo x > {in_home}", tmp_path)
    opened = sb.call_sandbox(context, "run_shell", {"command": "b"})
    assert opened.writable == [in_home] and in_home.is_file()          # created first, bound alone
    assert home not in opened.writable


@needs_bwrap
def test_file_bind_really_limits_writes_to_that_file(services, tmp_path, monkeypatch):
    # The files are the test's temporary ones, as with the default TMPDIR: with TMPDIR=/tmp/cg1 (the parallel shards)
    # tmp_path is a short /tmp/carlegid-pytest-* folder (tests/conftest.py) outside tempfile.gettempdir(), and the
    # deletion guard refused the overwrite of a user's file by a command without a dialog, before the sandbox ran
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    folder = tmp_path / "outside"
    folder.mkdir()
    target = folder / "notes.txt"
    target.write_text("old\n")
    sibling = folder / "sibling.txt"
    services.settings.agent.sandbox = "task"
    context = tool_context(services)
    approve(services, monkeypatch, f"echo new > {target}", tmp_path)              # what the user approved
    opened = sb.call_sandbox(context, "run_shell", {"command": f"echo new > {target}"})
    command = f"echo new > {target}; echo leak > {sibling}"            # what the code also tries
    plan = sb.plan_for(context, purpose=sb.PURPOSE_SHELL, writable=opened.writable, cwd=context.workspace,
                       network=False)
    assert plan.isolated
    run = asyncio.run(sb.run_sandboxed(plan, command, context.workspace, 30, workspace=context.workspace))
    assert target.read_text() == "new\n", run.output
    assert not sibling.exists()                               # the folder itself was never writable


def test_sandbox_prefix_accepts_file_binds(tmp_path):
    target = tmp_path / "one.txt"
    target.write_text("x")
    if not sb.bwrap_path():
        pytest.skip("bubblewrap not installed")
    prefix = sb.sandbox_prefix("workspace", tmp_path / "ws", extra_writable=[target])
    assert target.is_file() and str(target) in prefix         # not turned into a folder, no FileExistsError
    if sb.bwrap_works():
        done = subprocess.run([*prefix, "/bin/sh", "-c", f"echo y > {target}"], capture_output=True, timeout=30,
                              env=os.environ)
        assert done.returncode == 0 and target.read_text() == "y\n"
