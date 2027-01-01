"""
CarlEgid's own folders are never written by the agent's file tools (engine/coding/workspace/protected_paths.py), whatever the
permission mode: found during a benchmark run, where the agent edited the ORIGINAL task fixtures of the installation
folder instead of its working copy. Allowed: the chat's working folder and the project the user opened.
"""

from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path

import pytest

from engine.coding.workspace.checkpoints import record_before_change
from engine.coding.workspace.protected_paths import ProtectedPathError, write_problem
from engine.core.settings import PROJECT_ROOT


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture()
def context(services):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    services.permissions.set_full_access(conversation["id"], True)      # "approve all" must not open CarlEgid
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit)


@pytest.fixture()
def inside_carlegid():
    """A throw-away folder INSIDE the installation folder (removed at the end)."""
    folder = Path(tempfile.mkdtemp(prefix="protected-test-", dir=PROJECT_ROOT))
    (folder / "fixture.py").write_text("VALUE = 1\n", encoding="utf-8")
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def test_installation_folder_is_refused_but_workspace_and_outside_are_not(context, tmp_path, inside_carlegid):
    assert write_problem(inside_carlegid / "fixture.py", context)
    assert write_problem(PROJECT_ROOT / "bench" / "suite_v2" / "x.py", context)
    assert write_problem(PROJECT_ROOT / "engine" / "main.py", context)
    assert write_problem(context.workspace / "outputs" / "report.txt", context) is None
    assert write_problem(tmp_path / "project" / "app.py", context) is None


def test_data_folder_outside_the_installation_is_protected_too(context, services):
    data_dir = Path(services.settings.paths.data_dir).resolve()
    assert write_problem(data_dir / "chat_history.sqlite3", context)
    assert write_problem(data_dir / "memory" / "user.md", context)
    assert write_problem(context.workspace / "scripts" / "run.py", context) is None


def test_carlegid_opened_as_the_project_is_allowed(context, inside_carlegid):
    context.project_root = PROJECT_ROOT
    assert write_problem(inside_carlegid / "fixture.py", context) is None


def test_write_file_refuses_even_with_full_access(context, inside_carlegid):
    tool = context.services.tools.get("write_file")
    target = inside_carlegid / "new_file.py"
    result = run(tool.run({"path": str(target), "content": "x = 1\n"}, context))
    assert not result.ok and "CarlEgid's own" in result.output
    assert not target.exists()


def test_edit_file_refuses_and_leaves_the_file_unchanged(context, inside_carlegid):
    target = inside_carlegid / "fixture.py"
    context.services.file_reads.record(context.conversation_id, target, target.read_bytes())
    tool = context.services.tools.get("edit_file")
    result = run(tool.run({"path": str(target), "old_text": "VALUE = 1", "new_text": "VALUE = 2"}, context))
    assert not result.ok and "CarlEgid's own" in result.output
    assert target.read_text(encoding="utf-8") == "VALUE = 1\n"


def test_restore_point_is_the_last_line_of_defence(context, inside_carlegid):
    with pytest.raises(ProtectedPathError):
        record_before_change(context, inside_carlegid / "fixture.py", b"VALUE = 1\n")
    record_before_change(context, context.workspace / "outputs" / "ok.txt", None)      # allowed: no exception
