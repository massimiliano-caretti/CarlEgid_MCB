"""
list_directory resolves relative paths like read_file (coding review 2026-10-12, project-root discipline): from the
open project, never from the engine's process folder. "shapes" in a project is <project>/shapes; the bench model got
"not a folder: <CarlEgid>/shapes" and went looking for the project elsewhere. Without a project: the chat's working
folder. Absolute and "~" paths are untouched.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path


def make_context(services, project_root=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project_root)


def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def test_relative_folders_are_the_projects_not_the_process_folders(services, tmp_path, monkeypatch):
    from engine.tools.files.files import ListDirectoryTool

    project = tmp_path / "proj"
    (project / "shapes").mkdir(parents=True)
    (project / "shapes" / "circle.py").write_text("", encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "shapes").mkdir(parents=True)                      # a same-named folder where the process runs
    (elsewhere / "shapes" / "decoy.py").write_text("", encoding="utf-8")
    monkeypatch.chdir(elsewhere)
    tool = ListDirectoryTool()
    assert not getattr(tool, "paths_from_process_cwd", False)
    context = make_context(services, project_root=project)
    result = run(tool, {"path": "shapes"}, context)
    assert result.ok and result.output.splitlines()[0] == os.path.realpath(project / "shapes")
    assert "circle.py" in result.output and "decoy.py" not in result.output
    # The permission checks see the same path run() lists
    assert tool.target_paths({"path": "shapes"}, context) == [Path(os.path.realpath(project / "shapes"))]
    assert run(tool, {"path": "."}, context).output.splitlines()[0] == os.path.realpath(project)
    # Absolute paths and "~" are untouched
    assert run(tool, {"path": str(elsewhere / "shapes")}, context).output.splitlines()[0] == os.path.realpath(elsewhere / "shapes")
    assert tool.target_paths({}, context) == [Path(os.path.realpath(os.path.expanduser("~")))]
    # Without a project: the working folder of the chat
    bare = make_context(services)
    (bare.workspace / "outputs" / "a.txt").write_text("x", encoding="utf-8")
    listed = run(bare_tool := ListDirectoryTool(), {"path": "outputs"}, bare)
    assert listed.ok and "a.txt" in listed.output and listed.output.splitlines()[0] == os.path.realpath(bare.workspace / "outputs")
    assert bare_tool.target_paths({"path": "outputs"}, bare) == [Path(os.path.realpath(bare.workspace / "outputs"))]
    # A missing relative folder is reported with the project's path, never the process folder
    missing = run(tool, {"path": "nothing_here"}, context)
    assert not missing.ok and f"not a folder: {os.path.realpath(project)}/nothing_here" in missing.output
