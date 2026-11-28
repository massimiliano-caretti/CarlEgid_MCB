"""
Wave 2 (F-A): the destructive guard fails closed, guards python_session, and the impact of Python code covers every
way of running a program (asyncio subprocesses, os.exec*, os.spawn*, pty.spawn).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from engine.security.guards import destructive_guard as guard


def fake_context(tmp_path, permissions=None):
    return SimpleNamespace(conversation_id="c", workspace=tmp_path, project_root=None, code_root=tmp_path,
                           services=SimpleNamespace(permissions=permissions), emit=None)


def fake_tool(name="run_python"):
    return SimpleNamespace(name=name, group="code", permission_summary=lambda arguments: "summary")


# --------------------------------------------------------------------------- #
# 1. An analysis error is not "nothing destructive"
# --------------------------------------------------------------------------- #

def test_guard_asks_when_the_analysis_raises(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("parser bug")

    monkeypatch.setattr(guard, "assess_python", broken)
    monkeypatch.setattr(guard, "assess_shell", broken)
    refusal = asyncio.run(guard.guard_tool_call(fake_tool(), {"code": "x"}, fake_context(tmp_path), code="x"))
    assert refusal is not None and "DESTRUCTIVE ACTION REFUSED" in refusal.output       # nobody to confirm: refused

    asked = {}

    class Permissions:
        async def confirm_destructive(self, conversation_id, tool_name, arguments, summary, preview, emit):
            asked["preview"] = preview
            return "confirmed"

    context = fake_context(tmp_path, Permissions())
    assert asyncio.run(guard.guard_tool_call(fake_tool("run_shell"), {"command": "ls"}, context, command="ls")) is None
    assert asked["preview"]["items"] and asked["preview"]["items"][0]["command"] == "ls"   # explicit confirmation asked


def test_structural_check_defers_to_the_guard_when_parsing_raises(monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("parser bug")

    monkeypatch.setattr(guard, "shell_candidates", broken)
    assert guard.is_candidate("run_shell", {"command": "rm -rf ~/x"})


# --------------------------------------------------------------------------- #
# 2. python_session is guarded like run_python
# --------------------------------------------------------------------------- #

def test_python_session_is_a_guarded_tool():
    code = "import shutil\nshutil.rmtree('/srv/data')"
    assert "python_session" in guard.GUARDED_TOOLS
    assert guard.is_candidate("python_session", {"code": code})


def test_python_session_runs_the_guard_before_the_kernel(tmp_path, monkeypatch):
    from engine.tools.code import python_session as python_session_tools
    from engine.tools.framework.base import ToolResult

    seen = {}

    async def refuse(tool, arguments, context, *, code=None, command=None, cwd=None):
        seen.update(code=code, cwd=cwd)
        return ToolResult.failure("refused by the guard")

    monkeypatch.setattr(python_session_tools, "guard_tool_call", refuse)
    executed = []
    services = SimpleNamespace(kernels=SimpleNamespace(execute=lambda *a, **k: executed.append(a)))
    context = SimpleNamespace(conversation_id="c", workspace=tmp_path, services=services)
    result = asyncio.run(python_session_tools.PythonSessionTool().run({"code": "import os"}, context))
    assert not result.ok and "refused by the guard" in result.output
    assert seen == {"code": "import os", "cwd": tmp_path} and not executed


# --------------------------------------------------------------------------- #
# 3. Impact of Python code: every way of running a program
# --------------------------------------------------------------------------- #

def test_python_impact_covers_asyncio_exec_spawn_and_pty(tmp_path):
    from engine.security.permissions.impact import python_impact

    cases = {
        "import asyncio\nasyncio.create_subprocess_exec('rm', '-rf', '/srv/a')": "/srv/a",
        "import asyncio\nasyncio.create_subprocess_shell('rm -rf /srv/b')": "/srv/b",
        "import os\nos.execv('/bin/rm', ['rm', '-rf', '/srv/c'])": "/srv/c",
        "import os\nos.execl('/bin/rm', 'rm', '/srv/d')": "/srv/d",
        "import os\nos.spawnlp(os.P_WAIT, 'rm', 'rm', '/srv/e')": "/srv/e",
        "import os\nos.spawnv(os.P_WAIT, '/bin/rm', ['rm', '/srv/f'])": "/srv/f",
        "import pty\npty.spawn(['rm', '/srv/g'])": "/srv/g",
    }
    for code, deleted in cases.items():
        assert Path(deleted) in python_impact(code, tmp_path).deletes, code
    network = python_impact("import pty\npty.spawn(['curl', 'https://example.com/x'])", tmp_path)
    assert network.network and "example.com" in network.hosts


def test_destructive_rules_cover_the_l_variants_of_exec_and_spawn():
    from engine.security.guards.destructive_rules import python_candidates

    assert python_candidates("import os\nos.execl('/bin/rm', 'rm', '-rf', '/srv/data')")
    assert python_candidates("import os\nos.spawnlp(os.P_WAIT, 'rm', 'rm', '-rf', '/srv/data')")
    assert python_candidates("import os\nos.execlp('rm', 'rm', '-rf', '/srv/data')")       # unchanged
    assert not python_candidates("import os\nos.execl('/bin/ls', 'ls', '/srv')")
