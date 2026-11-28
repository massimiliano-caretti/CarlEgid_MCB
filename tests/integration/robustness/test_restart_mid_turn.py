"""
Fault injection (d): the engine stops in the middle of a coding turn (a file written, then a shell command running).

  - a clean stop (SIGTERM: ChatRunner.shutdown): the command's tree is killed, the turn is journaled as interrupted;
  - a crash (the old engine never cleans up; a new engine is built on the same database file, as after a reboot);
  - the sandboxed command of a crashed engine dies with it (bubblewrap --die-with-parent): the exact command line the
    turn ran is replayed in a child Python that is then killed with SIGKILL;
  - a crash in the middle of an atomic write leaves the old file whole.

After the restart: the chat is consistent (every tool call has a result, the interrupted turn is marked), the file
written before the stop is whole, no half-written file exists, and "Continue" resumes the turn.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from engine.agents.chat.request import ChatTurnRequest
from engine.agents.chat.runner import ChatRunner
from engine.agents.runs import turn_journal as tj
from engine.sandbox.core import process as process_module
from engine.storage.temporary_chat import chat_folder
from tests.support.fault_turns import (
    MODEL, kill_leftovers, live_processes, messages, offline_turns, request, sleeper, temp_leftovers, wait_until,
)
from tests.unit.agents.runs.test_crash_resume import drain, journal_rows, offline, read_until, restart, tool_call_chunk

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="reads /proc for the child processes")

PROJECT_ROOT = Path(__file__).resolve().parents[3]
APP = "def main():\n    return 42\n"
SHELL_MARKER, CRASH_MARKER, REPLAY_MARKER = 201, 202, 203


@pytest.fixture(autouse=True)
def _no_sleeper_left():
    yield
    for marker in (SHELL_MARKER, CRASH_MARKER, REPLAY_MARKER):
        kill_leftovers(marker)


def _coding_scripts(marker: int):
    return [[tool_call_chunk("write_file", {"path": "app.py", "content": APP})],
            [tool_call_chunk("run_shell", {"command": sleeper(marker), "timeout_s": 600})]]


async def _until_the_command_runs(runner, marker: int):
    """The turn is in its second tool call, the shell's grandchild alive. Returns (stream, conversation id)."""
    stream = runner.stream_turn(request("Write app.py and run the long check"))
    events = await read_until(stream, "tool_call")                  # write_file
    await read_until(stream, "tool_call")                           # run_shell
    assert await asyncio.to_thread(wait_until, lambda: live_processes(marker) != [])
    return stream, events[0]["conversation"]["id"]


def _consistent(services, conversation_id: str) -> list[dict]:
    """Every stored tool call has exactly one result; nothing after the last result claims the work was done."""
    rows = messages(services, conversation_id)
    calls = [call["id"] for m in rows if m["role"] == "assistant" for call in (m.get("tool_calls") or [])]
    results = [m["tool_call_id"] for m in rows if m["role"] == "tool"]
    assert sorted(calls) == sorted(results) and len(set(results)) == len(results)
    assert services.database.query("PRAGMA integrity_check")[0][0] == "ok"
    return rows


def _resume(services2, runner2, conversation_id: str) -> list[dict]:
    offline(services2, [[{"message": {"content": "Checked again: app.py is in place."}, "done": True}]])
    resume = ChatTurnRequest(conversation_id=conversation_id, message="", resume=True, model=MODEL, effort="fast",
                             language="en")
    return asyncio.run(drain(runner2.stream_turn(resume)))


def test_a_clean_stop_mid_command_kills_it_and_the_turn_resumes(services, isolated_settings):
    offline_turns(services, _coding_scripts(SHELL_MARKER), tools=("write_file", "run_shell"))
    runner = ChatRunner(services)

    async def scenario():
        stream, conversation_id = await _until_the_command_runs(runner, SHELL_MARKER)
        await runner.shutdown()                                     # SIGTERM: the lifespan stops the turns
        await drain(stream)
        return conversation_id

    conversation_id = asyncio.run(scenario())
    assert wait_until(lambda: live_processes(SHELL_MARKER) == [])   # no orphan: the command's tree is gone
    row = journal_rows(services)[0]
    assert row["state"] == tj.STATE_INTERRUPTED and row["reason"] == tj.REASON_SHUTDOWN
    services.database.close()

    services2, runner2, recovered = restart(isolated_settings)
    try:
        assert [r["conversation_id"] for r in recovered] == [conversation_id]
        folder = chat_folder(isolated_settings.paths.workspace_dir, conversation_id, "workspace")
        assert (folder / "app.py").read_text() == APP and temp_leftovers(folder) == []
        rows = _consistent(services2, conversation_id)
        assert rows[0]["content"] == "Write app.py and run the long check"
        assert runner2.journal.interrupted(conversation_id)["turn"]
        events = _resume(services2, runner2, conversation_id)
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
        assert messages(services2, conversation_id)[-1]["content"] == "Checked again: app.py is in place."
        assert runner2.journal.interrupted(conversation_id) is None and journal_rows(services2) == []
    finally:
        services2.database.close()


def test_a_crash_mid_command_is_recovered_on_the_next_start(services, isolated_settings):
    offline_turns(services, _coding_scripts(CRASH_MARKER), tools=("write_file", "run_shell"))
    runner = ChatRunner(services)

    async def scenario():
        stream, conversation_id = await _until_the_command_runs(runner, CRASH_MARKER)
        services2, runner2, recovered = restart(isolated_settings)   # the old engine is "dead": no cleanup ran
        try:
            assert [r["conversation_id"] for r in recovered] == [conversation_id]
            info = runner2.journal.interrupted(conversation_id)
            assert info["reason"] == tj.REASON_CRASH and info["last_tool"]["name"] == "run_shell"
            rows = _consistent(services2, conversation_id)
            synthetic = [m for m in rows if m["role"] == "tool" and m["content"] == tj.SYNTHETIC_TOOL_RESULT]
            assert len(synthetic) == 1 and synthetic[0]["tool_ok"] is False   # the cut call is marked, not done
            assert [m["tool_ok"] for m in rows if m["role"] == "tool"] == [True, False]
            folder = chat_folder(isolated_settings.paths.workspace_dir, conversation_id, "workspace")
            assert (folder / "app.py").read_text() == APP and temp_leftovers(folder) == []
            offline(services2, [[{"message": {"content": "Resumed."}, "done": True}]])
            events = await drain(runner2.stream_turn(ChatTurnRequest(
                conversation_id=conversation_id, message="continua", model=MODEL, effort="fast", language="en")))
            assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
        finally:
            services2.database.close()
            for task in list(runner._active.values()):          # the old process's leftovers (test hygiene)
                task.cancel()
            await asyncio.sleep(0.2)
            await stream.aclose()

    asyncio.run(scenario())


def test_the_sandboxed_command_of_a_killed_engine_dies_with_it(services, tmp_path, monkeypatch):
    """The exact spawn of the turn's run_shell, replayed in a child Python killed with SIGKILL (a hard crash)."""
    spawned: list[dict] = []

    async def spy(command, cwd, timeout_s, shell=False, extra_env=None, stdout_file=None, base_env=None):
        spawned.append({"command": command, "cwd": str(cwd), "shell": shell, "env": {**(base_env or os.environ),
                                                                                    **(extra_env or {})}})
        return 0, "recorded"

    monkeypatch.setattr(process_module, "run_process", spy)
    offline_turns(services, [[tool_call_chunk("run_shell", {"command": sleeper(REPLAY_MARKER), "timeout_s": 600})]],
                  tools=("run_shell",))
    asyncio.run(drain(ChatRunner(services).stream_turn(request("Run the long check"))))
    assert len(spawned) == 1
    if "bwrap" not in json.dumps(spawned[0]["command"]):
        pytest.skip("no bubblewrap sandbox on this machine: a crashed engine's host command outlives it (known limit)")
    spec = tmp_path / "spawn.json"
    spec.write_text(json.dumps(spawned[0]))
    child = (f"import asyncio, json, sys; sys.path.insert(0, {str(PROJECT_ROOT)!r})\n"
             "from engine.sandbox.core.process import run_process\n"
             f"s = json.load(open({str(spec)!r}))\n"
             "asyncio.run(run_process(s['command'], s['cwd'], 600, shell=s['shell'], base_env=s['env']))\n")
    engine = subprocess.Popen([sys.executable, "-c", child], cwd=tmp_path)
    try:
        assert wait_until(lambda: live_processes(REPLAY_MARKER) != [], 30)
        os.kill(engine.pid, signal.SIGKILL)                            # no cleanup code runs in the engine
        engine.wait(10)
        assert wait_until(lambda: live_processes(REPLAY_MARKER) == [])
    finally:
        if engine.poll() is None:
            engine.kill()


def test_a_crash_inside_an_atomic_write_leaves_the_old_file_whole(tmp_path):
    """SIGKILL between the temporary file's fsync and the rename: the target is the old file, byte for byte."""
    target = tmp_path / "app.py"
    target.write_text(APP)
    child = (f"import os, signal, sys; sys.path.insert(0, {str(PROJECT_ROOT)!r})\n"
             "from engine.core import atomic_write as w\n"
             "w.os.replace = lambda *a: os.kill(os.getpid(), signal.SIGKILL)\n"
             f"w.atomic_write({str(target)!r}, 'half' * 10000)\n")
    done = subprocess.run([sys.executable, "-c", child], timeout=60)
    assert done.returncode == -signal.SIGKILL
    assert target.read_text() == APP
    # KNOWN LIMIT: the hidden temporary file of the cut write stays next to it (never read as the file)
    assert all(path.name.startswith(".app.py.") for path in temp_leftovers(tmp_path))
