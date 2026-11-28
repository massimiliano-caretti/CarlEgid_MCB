"""
Fault injection (c): a tool hangs during a chat turn.

  - run_shell past its timeout: the command's whole tree is killed (the grandchild `sleep` too, inside the sandbox's
    pid namespace), the model reads "timed out" and the turn goes on to an answer that says the step failed;
  - a tool whose helper program outlives the tool's own time limit (processes.run in a worker thread): killed, the
    call is a failed step, the turn goes on;
  - a tool with no time limit of its own that never returns: nothing ends it but Stop (KNOWN LIMIT: the loop has no
    per-call ceiling). Stop ends the turn with the interrupted mark, its programs killed, nothing left to resume.

Real short-lived child processes (a `sleep` with a unique command line, see tests/support/fault_turns.py), no model.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import zlib

import pytest

from engine.agents.chat.runner import ChatRunner
from engine.core.platform import processes
from engine.tools.code import execution
from engine.tools.framework.base import Tool, ToolResult
from tests.support.fault_turns import (
    conversation_of, kill_leftovers, live_processes, messages, of_type, offline_turns, request, run_turn, sleeper,
    wait_until,
)
from tests.unit.agents.runs.test_crash_resume import journal_rows, read_until, tool_call_chunk

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="reads /proc for the child processes")

FINAL = [{"message": {"content": "Finished."}, "done": True}]


class HelperProgramTool(Tool):
    """A domain-style tool: a synchronous helper starts a program and gives it `limit_s` seconds."""
    name = "slow_render"
    description = "renders slowly"
    input_schema = {"type": "object", "properties": {}}
    read_only = True

    def __init__(self, marker: int, limit_s: float | None):
        self.marker, self.limit_s = marker, limit_s

    async def run(self, arguments, context):
        line = ["/bin/sh", "-c", sleeper(self.marker)]
        await asyncio.to_thread(processes.run, line, capture_output=True, timeout=self.limit_s)
        return ToolResult(output="rendered")


class NeverReturnsTool(Tool):
    """A tool with no limit of its own: it starts a program, then waits forever on something that never comes."""
    name = "wait_forever"
    description = "waits"
    input_schema = {"type": "object", "properties": {}}
    read_only = True

    def __init__(self, marker: int):
        self.marker = marker

    async def run(self, arguments, context):
        line = ["/bin/sh", "-c", sleeper(self.marker)]
        await asyncio.to_thread(processes.run, line, capture_output=True, timeout=600)
        return ToolResult(output="never")


@pytest.fixture()
def marker(request):
    number = 100 + zlib.crc32(request.node.name.encode()) % 900
    yield number
    kill_leftovers(number)


def _final_text(services, conversation_id):
    return messages(services, conversation_id)[-1]["content"]


def test_run_shell_past_its_timeout_is_killed_and_the_turn_goes_on(services, monkeypatch, marker):
    monkeypatch.setattr(execution, "MIN_CALL_TIMEOUT_S", 1.0)
    offline_turns(services, [[tool_call_chunk("run_shell", {"command": sleeper(marker), "timeout_s": 1})], FINAL],
                  tools=("run_shell",))
    runner = ChatRunner(services)
    events = run_turn(runner, request("Run the long job"))
    conversation_id = conversation_of(events)
    result = of_type(events, "tool_result")[0]
    assert not result["ok"] and "Timed out after 1 seconds" in result["output"] and "started" in result["output"]
    assert wait_until(lambda: live_processes(marker) == [])                 # the grandchild sleep is gone too
    assert events[-1]["type"] == "done" and not of_type(events, "error")
    final = _final_text(services, conversation_id)
    assert "run_shell failed" in final and "Timed out" in final          # never reported as a success
    assert journal_rows(services) == []


def test_a_helper_program_past_the_tools_limit_is_killed(services, marker):
    tool = HelperProgramTool(marker, limit_s=1.0)
    offline_turns(services, [[tool_call_chunk(tool.name, {})], FINAL], tools=())
    chosen = [tool]

    async def select(*args, **kwargs):
        return chosen
    services.tool_selector.select = select
    services.permissions.set_policy(tool.name, "auto")
    runner = ChatRunner(services)
    events = run_turn(runner, request("Render it"))
    result = of_type(events, "tool_result")[0]
    assert not result["ok"] and "TimeoutExpired" in result["output"]
    assert wait_until(lambda: live_processes(marker) == [])
    assert events[-1]["type"] == "done" and not of_type(events, "error")
    assert "slow_render failed" in _final_text(services, conversation_of(events))


def test_a_tool_that_never_returns_ends_with_stop_and_leaves_no_process(services, marker):
    tool = NeverReturnsTool(marker)
    offline_turns(services, [[tool_call_chunk(tool.name, {})], FINAL], tools=())
    chosen = [tool]

    async def select(*args, **kwargs):
        return chosen
    services.tool_selector.select = select
    services.permissions.set_policy(tool.name, "auto")
    runner = ChatRunner(services)

    async def scenario():
        stream = runner.stream_turn(request("Wait for it"))
        events = await read_until(stream, "tool_call")
        assert await asyncio.to_thread(wait_until, lambda: live_processes(marker) != [])
        conversation_id = conversation_of(events)
        runner.stop(conversation_id)                                    # the person presses Stop
        events += [json.loads(sse[6:]) async for sse in stream]
        return conversation_id, events

    conversation_id, events = asyncio.run(scenario())
    assert events[-1]["type"] == "done" and not of_type(events, "tool_result")
    assert wait_until(lambda: live_processes(marker) == [])
    rows = messages(services, conversation_id)
    assert rows[0]["role"] == "user"
    assert rows[-1]["role"] == "tool" and not rows[-1]["tool_ok"] and "interrupted by the user" in rows[-1]["content"]
    calls = [call["id"] for m in rows if m["role"] == "assistant" for call in (m.get("tool_calls") or [])]
    answered = {m["tool_call_id"] for m in rows if m["role"] == "tool"}
    assert set(calls) <= answered                                       # no tool call left without a result
    assert journal_rows(services) == [] and runner.journal.interrupted(conversation_id) is None


def test_the_shell_timeout_kills_the_tree_outside_a_turn_too(marker):
    """The host fallback (no sandbox): processes.run kills the process group, the grandchild included."""
    with pytest.raises(subprocess.TimeoutExpired):
        processes.run(["/bin/sh", "-c", sleeper(marker)], capture_output=True, timeout=1.0)
    assert wait_until(lambda: live_processes(marker) == [])
