"""
Shared cancellable process runner (engine/core/platform/processes.py): programs started from worker threads die, whole
trees, on timeout and when the task is stopped; partial output kept, output bounded. A call from outside a model's turn
(engine/agents/loop/invoke.py: the Media studio, a scheduled job) has the same scope, and a tool's own scope nests in
it.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core.platform import processes
from engine.core.platform.os_support import pid_alive
from engine.tools.framework.base import Tool, ToolResult

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell script")


def _tree_script(pid_file: Path) -> list[str]:
    """A shell that starts a grandchild `sleep`, writes its pid, prints a line, then waits."""
    return ["/bin/sh", "-c", f'sleep 60 & echo $! > "{pid_file}"; echo started; wait']


def _wait_for(predicate, seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def _gone(pid: int) -> bool:
    try:
        os.waitpid(pid, os.WNOHANG)                  # reap it if it happens to be our child
    except ChildProcessError:
        pass
    return not pid_alive(pid) or _zombie(pid)


def _zombie(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().split()[2] == "Z"
    except (OSError, IndexError):
        return False


def test_run_matches_subprocess_run():
    done = processes.run([sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"],
                         capture_output=True, text=True, timeout=30)
    assert (done.returncode, done.stdout, done.stderr) == (3, "out\n", "err\n")
    done = processes.run([sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read().upper())"],
                         input="abc", capture_output=True, text=True, timeout=30)
    assert done.stdout == "ABC"
    done = processes.run([sys.executable, "-c", "print('x')"], capture_output=True, timeout=30)
    assert done.stdout.strip() == b"x"
    with pytest.raises(subprocess.CalledProcessError):
        processes.run([sys.executable, "-c", "raise SystemExit(1)"], check=True, timeout=30)


def test_timeout_kills_the_tree_and_keeps_the_partial_output(tmp_path):
    pid_file = tmp_path / "pid"
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        processes.run(_tree_script(pid_file), capture_output=True, text=True, timeout=1.5)
    assert time.monotonic() - started < 15
    assert "started" in caught.value.output
    grandchild = int(pid_file.read_text())
    assert _wait_for(lambda: _gone(grandchild))


def test_output_is_bounded_head_and_tail():
    code = "import sys; sys.stdout.write('A' * 5000 + 'B' * 100000 + 'Z' * 5000)"
    done = processes.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30,
                         max_output_bytes=10000)
    assert done.stdout.startswith("A" * 5000) and done.stdout.endswith("Z" * 5000)
    assert "bytes of output omitted" in done.stdout and len(done.stdout) < 10_100


def test_a_cancelled_scope_refuses_new_programs():
    with processes.ProcessScope() as scope:
        scope.kill_all(cancel=True)
        with pytest.raises(processes.ProcessCancelled):
            processes.run([sys.executable, "-c", "print(1)"], capture_output=True, timeout=30)


def test_cancelling_the_awaiting_task_kills_the_thread_programs(tmp_path):
    pid_file = tmp_path / "pid"

    async def main():
        async def work():
            with processes.ProcessScope():
                await asyncio.to_thread(processes.run, _tree_script(pid_file), capture_output=True, timeout=120)
        task = asyncio.create_task(work())
        await asyncio.to_thread(_wait_for, lambda: pid_file.exists() and pid_file.read_text().strip())
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    grandchild = int(pid_file.read_text())
    assert _wait_for(lambda: _gone(grandchild))


class SlowProgramTool(Tool):
    """A domain-style tool: a synchronous helper in a worker thread starts a long program."""
    name = "slow_render"
    description = "renders slowly"
    input_schema = {"type": "object", "properties": {}}
    read_only = True

    def __init__(self, pid_file: Path):
        self.pid_file = pid_file

    async def run(self, arguments, context):
        await asyncio.to_thread(processes.run, _tree_script(self.pid_file), capture_output=True, timeout=600)
        return ToolResult(output="done")


def test_a_stopped_turn_kills_the_sleeping_child_process_tree(services, tmp_path):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    async def prompt():
        return "system"

    pid_file = tmp_path / "pid"
    services.permissions.set_policy(SlowProgramTool.name, "auto")      # no dialog: the call runs at once
    conversation = services.conversations.create_conversation()
    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit)
    model = SimpleNamespace(name="m", has_tools=True, has_thinking=False, has_vision=False)
    loop = AgentLoop(services, AgentConfig(model=model, tools=[SlowProgramTool(pid_file)]),
                     EphemeralTranscript("task", 4096), context, prompt)

    async def main():
        task = asyncio.create_task(loop._execute_tool_calls([{"id": "c1", "name": "slow_render", "arguments": {}}]))
        assert await asyncio.to_thread(_wait_for, lambda: pid_file.exists() and pid_file.read_text().strip(), 30)
        task.cancel()                                # the user pressed Stop
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    grandchild = int(pid_file.read_text())
    assert _wait_for(lambda: _gone(grandchild))


def test_nested_scopes_each_end_their_own_programs(tmp_path):
    with processes.ProcessScope() as outer:
        with processes.ProcessScope() as inner:
            assert processes.current_scope() is inner
        assert processes.current_scope() is outer
        done = processes.run([sys.executable, "-c", "print('after')"], capture_output=True, text=True, timeout=30)
        assert done.stdout == "after\n"                # the outer scope still runs programs after the inner one
    assert processes.current_scope() is None


class OwnScopeTool(SlowProgramTool):
    """A tool that opens its own scope, as separate_audio does (its program ends before its GPU use is released)."""
    name = "slow_render_own_scope"

    async def run(self, arguments, context):
        with processes.ProcessScope():
            return await super().run(arguments, context)


@pytest.mark.parametrize("tool_class", [SlowProgramTool, OwnScopeTool])
def test_a_stopped_call_from_outside_a_turn_kills_the_child_process_tree(services, tmp_path, tool_class):
    from engine.agents.loop import invoke
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    pid_file = tmp_path / "pid"
    tool = tool_class(pid_file)
    conversation = services.conversations.create_conversation()
    context = ToolContext(conversation_id=conversation["id"], model_name="", services=services, emit=emit)

    async def main():
        assert processes.current_scope() is None     # the Media studio's job, a scheduled call: no scope of its own
        task = asyncio.create_task(invoke.invoke_tool(services, context, tool.name, {}, invoke.ORIGIN_API, tool=tool))
        assert await asyncio.to_thread(_wait_for, lambda: pid_file.exists() and pid_file.read_text().strip(), 30)
        task.cancel()                                # Stop in the Media studio
        with pytest.raises(asyncio.CancelledError):
            await task
        grandchild = int(pid_file.read_text())       # gone now, not when its 60 s are over
        assert await asyncio.to_thread(_wait_for, lambda: _gone(grandchild))

    asyncio.run(main())


def test_a_call_from_outside_a_turn_that_ends_normally_keeps_its_result(services, tmp_path):
    from engine.agents.loop import invoke
    from engine.tools.framework.base import ToolContext

    class QuickTool(OwnScopeTool):
        name = "quick_render"

        async def run(self, arguments, context):
            with processes.ProcessScope():
                done = await asyncio.to_thread(processes.run, [sys.executable, "-c", "print('rendered')"],
                                               capture_output=True, text=True, timeout=30)
            return ToolResult(output=done.stdout.strip())

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation()
    context = ToolContext(conversation_id=conversation["id"], model_name="", services=services, emit=emit)
    tool = QuickTool(tmp_path / "pid")
    result = asyncio.run(invoke.invoke_tool(services, context, tool.name, {}, invoke.ORIGIN_SCHEDULER, tool=tool))
    assert result.ok and result.output == "rendered" and processes.current_scope() is None
