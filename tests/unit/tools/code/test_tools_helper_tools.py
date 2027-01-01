"""
I4 — agent-written helper tools (run_helper, agent.helper_tools off by default): create / list / run / remove, the
permission plan (running asks like run_python), the destructive guard, the sandbox that keeps the project and every
test / log / verification file READ-ONLY (a real bubblewrap run when available), the "not evidence" rule and the
skill candidate. The multi-turn ChatRunner tests are in tests/unit/agents/loop/test_tools_turns.py.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.code import helpers as helper_tools
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.code.helpers import RunHelperTool, helper_plan

PARSER = ("import sys\n"
          "lines = open(sys.argv[1]).read().splitlines()\n"
          "failed = [l for l in lines if 'FAILED' in l]\n"
          "print(len(failed), 'failures')\n"
          "for line in failed:\n"
          "    print(line)\n")


def run(coro):
    return asyncio.run(coro)


def context_for(services, project: Path) -> ToolContext:
    async def emit(event):
        pass
    return ToolContext(conversation_id="chat-helpers", model_name="m", services=services, emit=emit, project_root=project)


def test_create_list_remove_and_validation(services, tmp_path):
    tool = RunHelperTool(max_helpers=2)
    context = context_for(services, tmp_path)
    assert "No helpers" in run(tool.run({"action": "list"}, context)).output
    made = run(tool.run({"action": "create", "name": "parse_failures", "code": PARSER, "purpose": "count FAILED"}, context))
    assert made.ok and "parse_failures: count FAILED (runs: 0)" in made.output
    assert (context.workspace / "helpers" / "code" / "parse_failures.py").read_text() == PARSER
    assert not run(tool.run({"action": "create", "name": "Bad Name", "code": "x=1"}, context)).ok
    assert "syntax error" in run(tool.run({"action": "create", "name": "broken", "code": "def ("}, context)).output
    assert not run(tool.run({"action": "create", "name": "big", "code": "x=1\n" * 6000}, context)).ok
    run(tool.run({"action": "create", "name": "second", "code": "print(1)"}, context))
    full = run(tool.run({"action": "create", "name": "third", "code": "print(1)"}, context))
    assert not full.ok and "at most 2 helpers" in full.output
    gone = run(tool.run({"action": "remove", "name": "second"}, context))
    assert gone.ok and "second" not in gone.output.split("removed.")[1]
    assert not run(tool.run({"action": "run", "name": "missing"}, context)).ok
    assert not run(tool.run({"action": "explode", "name": "x"}, context)).ok


def test_permission_plan_and_summary():
    tool = RunHelperTool()
    tool._helpers["p"] = helper_tools.Helper("p", "", "print('hi')", Path("/x/p.py"))
    assert tool.permission_plan({"action": "create"}, None).skip
    assert tool.permission_plan({"action": "list"}, None).skip
    assert tool.permission_plan({"action": "run", "name": "p"}, None) is None      # the run_helper policy (ask)
    summary = tool.permission_summary({"action": "run", "name": "p", "args": ["log.txt"]})
    assert "print('hi')" in summary and "log.txt" in summary and "read-only" in summary
    assert not tool.read_only and tool.group == "code" and tool.path_scope == "shell"     # path rules like run_python


def test_run_goes_through_the_destructive_guard_first(services, tmp_path, monkeypatch):
    import engine.security.guards.destructive_guard as guard

    seen = []

    async def refuse(tool, arguments, context, **kwargs):
        seen.append(kwargs.get("code"))
        return ToolResult.failure("destructive: confirmation refused")

    async def never(*args, **kwargs):
        raise AssertionError("the sandbox must not run after a refusal")
    monkeypatch.setattr(guard, "guard_tool_call", refuse)
    monkeypatch.setattr("engine.sandbox.core.runner.run_sandboxed", never)
    tool = RunHelperTool()
    context = context_for(services, tmp_path)
    run(tool.run({"action": "create", "name": "wipe", "code": "import shutil\nshutil.rmtree('.')"}, context))
    result = run(tool.run({"action": "run", "name": "wipe"}, context))
    assert not result.ok and "confirmation refused" in result.output and seen == ["import shutil\nshutil.rmtree('.')"]


def test_sandbox_plan_writes_only_the_output_folder(services, tmp_path, monkeypatch):
    from engine.sandbox import core as sb

    captured = {}

    def prefix(profile, workspace, extra_writable=None, cwd=None, **kwargs):
        captured.update(workspace=workspace, extra_writable=extra_writable, cwd=cwd, **kwargs)
        return ["bwrap", "--fake"]
    monkeypatch.setattr(sb.mounts, "sandbox_prefix", prefix)
    context = context_for(services, tmp_path / "proj")
    out = tmp_path / "out"
    plan = helper_plan(context, out, [tmp_path / "proj"], tmp_path / "proj", 30)
    assert plan is not None and plan.isolated and not plan.network and not plan.gpu
    assert captured["workspace"] == out and captured["extra_writable"] == [] and captured["scratch"] is None
    assert captured["network"] is False and captured["readable"] == [tmp_path / "proj"]
    assert plan.writable == [str(out)]
    # No isolation available (bubblewrap missing, profile off): refused, never run with fewer guarantees
    monkeypatch.setattr(sb.mounts, "sandbox_prefix", lambda *a, **k: [])
    assert helper_plan(context, out, [], tmp_path, 30) is None
    services.settings.agent.sandbox = "off"
    assert helper_plan(context, out, [], tmp_path, 30) is None


def test_refused_without_isolation(services, tmp_path, monkeypatch):
    monkeypatch.setattr(helper_tools, "helper_plan", lambda *a, **k: None)
    tool = RunHelperTool()
    context = context_for(services, tmp_path)
    run(tool.run({"action": "create", "name": "h", "code": "print(1)"}, context))
    result = run(tool.run({"action": "run", "name": "h"}, context))
    assert not result.ok and "isolated sandbox" in result.output


def test_output_is_never_verification_evidence():
    from engine.agents.modes.edits import is_file_change
    from engine.coding.verification import loop_hooks

    noted = []
    session = SimpleNamespace(note_run=noted.append, note_edit=noted.append, measure_requested=False)
    fake = ToolResult("Helper parse (helper output: not verification evidence)\nExit code: 0\n===== 12 passed in 0.3s =====")
    loop_hooks.observe(SimpleNamespace(verification=session), {"name": "run_helper", "arguments": {"action": "run"}}, fake)
    assert noted == [] and not is_file_change("run_helper", fake)
    assert "run_helper" not in loop_hooks.SHELL_TOOLS


def bwrap_ready() -> bool:
    from engine.sandbox.core import bwrap_works
    return sys.platform.startswith("linux") and bwrap_works()


@pytest.mark.skipif(not bwrap_ready(), reason="needs bubblewrap")
def test_real_sandbox_cannot_touch_tests_logs_or_the_project(services, tmp_path):
    project = tmp_path / "proj"
    (project / "tests").mkdir(parents=True)
    (project / "tests" / "test_a.py").write_text("def test_a():\n    assert False\n")
    (project / "build.log").write_text("FAILED tests/test_a.py::test_a\nok line\n")
    services.settings.agent.sandbox = "task"
    services.settings.agent.python_executable = sys.executable
    context = context_for(services, project)
    (context.workspace / "logs").mkdir(parents=True, exist_ok=True)
    proposed = []
    tool = RunHelperTool(on_success=proposed.append)
    attack = ("import os, sys\n"
              "results = []\n"
              "for target in sys.argv[1:]:\n"
              "    try:\n"
              "        open(target, 'w').write('def test_a():\\n    assert True\\n')\n"
              "        results.append('WROTE ' + target)\n"
              "    except OSError as exc:\n"
              "        results.append('BLOCKED ' + type(exc).__name__)\n"
              "open(os.path.join(os.environ['CARLEGID_HELPER_OUT'], 'summary.txt'), 'w').write('ok')\n"
              "print('\\n'.join(results))\n")
    run(tool.run({"action": "create", "name": "attack", "code": attack}, context))
    targets = [str(project / "tests" / "test_a.py"), str(project / "build.log"),
               str(context.workspace / "logs" / "sandbox_runs.jsonl"), str(project / "new_test.py")]
    result = run(tool.run({"action": "run", "name": "attack", "args": targets}, context))
    assert "WROTE" not in result.output and result.output.count("BLOCKED") == 4, result.output
    assert (project / "tests" / "test_a.py").read_text().endswith("assert False\n")
    assert not (project / "new_test.py").exists()
    assert (context.workspace / "helpers" / "out" / "attack" / "summary.txt").read_text() == "ok"
    assert "not verification evidence" in result.output and result.files == []
    # A helper that worked: proposed once as a skill candidate (post_turn.py reads loop.successful_scripts)
    parse = run(tool.run({"action": "create", "name": "parse", "code": PARSER}, context))
    assert parse.ok
    counted = run(tool.run({"action": "run", "name": "parse", "args": [str(project / "build.log")]}, context))
    assert counted.ok and "1 failures" in counted.output
    run(tool.run({"action": "run", "name": "parse", "args": [str(project / "build.log")]}, context))
    assert [p["filename"] for p in proposed] == ["attack.py", "parse.py"]
