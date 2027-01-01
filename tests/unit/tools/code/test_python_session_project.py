"""
The Python session runs in the open project (coding review 2026-10-12, project-root discipline): a kernel started in
the chat's working folder made `import <project module>` fail, and the model concluded the project lived elsewhere.
  - the kernel's current folder is the project and the project's own modules import directly (project first on
    sys.path, as run_python's PYTHONPATH); figures and files still go to the chat's outputs/
  - a kernel running in another folder is restarted when the folder changes (the reply says so, variables lost)
  - the tool hands the kernel, the sandbox plan, the impact of the code and the destructive guard the same folder
  - agent.python_session_in_project off: the working folder of the chat, as before; without a project the working
    folder in both modes
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from engine.tools.code.python_session import KernelManager, PythonSessionTool, session_folder

PYTHON = sys.executable


def tool_context(services, project=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit, project_root=project)


def test_kernel_runs_in_the_project_and_imports_its_modules(tmp_path):
    project, workspace = tmp_path / "proj", tmp_path / "ws"
    project.mkdir()
    workspace.mkdir()
    (project / "ledger_report.py").write_text("VALUE = 42\n", encoding="utf-8")
    manager = KernelManager()

    async def scenario():
        reply = await manager.execute("c", "import os, sys\nimport ledger_report\nprint(os.getcwd())\n"
                                      "print(sys.path[0])\nledger_report.VALUE", Path(PYTHON), workspace, 60, "off",
                                      cwd=project)
        default = await manager.execute("d", "import os\nos.getcwd()", Path(PYTHON), workspace, 60, "off")
        await manager.shutdown()
        return reply, default

    reply, default = asyncio.run(scenario())
    assert reply["ok"], reply
    assert reply["stdout"].split() == [os.path.realpath(project)] * 2 and reply["result"] == "42"
    assert (workspace / "outputs").is_dir()                       # the chat's outputs/ stays the place of the figures
    assert default["result"] == repr(os.path.realpath(workspace))    # no folder given: the working folder, as before


def test_kernel_restarts_when_its_folder_changes(tmp_path):
    first_folder, second_folder, workspace = tmp_path / "a", tmp_path / "b", tmp_path / "ws"
    for folder in (first_folder, second_folder, workspace):
        folder.mkdir()
    manager = KernelManager()

    async def scenario():
        run = lambda code, cwd: manager.execute("c", code, Path(PYTHON), workspace, 60, "off", cwd=cwd)   # noqa: E731
        await run("x = 1", first_folder)
        same = await run("x", first_folder)
        moved = await run("import os\nos.getcwd()", second_folder)
        lost = await run("'x' in dir()", second_folder)
        await manager.shutdown()
        return same, moved, lost

    same, moved, lost = asyncio.run(scenario())
    assert same["result"] == "1" and "notice" not in same
    assert "restarted in" in moved["notice"] and moved["result"] == repr(os.path.realpath(second_folder))
    assert lost["result"] == "False"


def test_tool_hands_the_project_to_kernel_plan_impact_and_guard(services, tmp_path, monkeypatch):
    from engine.tools.code import python_session as module

    captured, guarded = {}, {}

    class Kernels:
        async def execute(self, conversation_id, code, python, workspace, timeout_s, sandbox_mode="workspace", plan=None,
                          cwd=None):
            captured.update(workspace=workspace, cwd=cwd, plan=plan)
            return {"ok": True, "stdout": "", "result": None, "figures": [], "error": None}

    async def guard(tool, arguments, context, *, code=None, command=None, cwd=None):
        guarded["cwd"] = cwd
        return None

    services.kernels = Kernels()
    monkeypatch.setattr(module, "guard_tool_call", guard)
    project = tmp_path / "proj"
    project.mkdir()
    context = tool_context(services, project)
    tool = PythonSessionTool()
    code = "open('notes.txt', 'w').write('x')"
    assert asyncio.run(tool.run({"code": code}, context)).ok
    assert captured["cwd"] == project and captured["workspace"] == context.workspace and captured["plan"].net_cwd == project
    assert guarded["cwd"] == project and tool.path_base(context) == project
    assert Path(os.path.realpath(project / "notes.txt")) in tool.call_impact({"code": code}, context).writes
    # Setting off: the working folder of the chat, as before
    services.settings.agent.python_session_in_project = False
    assert session_folder(context) == context.workspace and tool.path_base(context) == context.workspace
    assert asyncio.run(tool.run({"code": "1"}, context)).ok and captured["cwd"] == context.workspace
    assert guarded["cwd"] == context.workspace
    # Without a project the session runs in the working folder in both modes
    services.settings.agent.python_session_in_project = True
    bare = tool_context(services)
    assert session_folder(bare) == bare.workspace == bare.code_root
