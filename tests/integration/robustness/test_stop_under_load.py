"""
Fault injection (T40 a): the engine stops under load. Two chats work at once with a scripted model:

  chat A (coding)  a background process of the chat terminal (shell_session start), a Python session whose code
                   started a child process, then two coder sub-agents in parallel (delegate_parallel: one in the
                   project, the other in an isolated worktree), each running a long command (run_shell);
  chat B (arena)   an arena whose first attempt runs the project's tests (a long command) in its worktree.

Every long command is a `sleep 86<n>.5` (tests/support/fault_turns.py), found on the host by its command line.

  - engine shutdown (SIGTERM: the lifespan's shutdown_services): every process ends (the sub-agents' and the arena's
    commands, the background process, the Python session and its child), the arena's worktrees and the isolated
    sub-agent's are removed, both turns are journaled as interrupted and their chats stay consistent;
  - Stop of both chats by the user: the turns' own commands end (sub-agents, arena) while the chat's background
    process and Python session stay, as they do after any turn (the chat's, not the turn's); nothing is left to
    resume.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from engine.agents.chat.runner import ChatRunner
from engine.agents.runs import turn_journal as tj
from engine.app.main import shutdown_services
from tests.support.fault_turns import (
    MODEL, kill_leftovers, live_processes, messages, offline_turns, request, sleeper, wait_until,
)
from tests.unit.agents.runs.test_crash_resume import restart, tool_call_chunk

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="reads /proc for the child processes")

BACKGROUND, KERNEL_CHILD, SUB_ONE, SUB_TWO, ARENA = 301, 302, 303, 304, 305
MARKERS = (BACKGROUND, KERNEL_CHILD, SUB_ONE, SUB_TWO, ARENA)
TOOLS = ("shell_session", "python_session", "delegate_parallel", "run_shell", "arena")
ANALYSIS = "[Before using the tools]"     # the loop's analysis request (engine/agents/loop/common.py, one_plan.py)
KERNEL_CODE = ("import subprocess\n"
               f"child = subprocess.Popen(['sleep', '86{KERNEL_CHILD}.5'])\n"
               "print('child started', child.pid)\n")


@pytest.fixture(autouse=True)
def _no_sleeper_left():
    yield
    for marker in MARKERS:
        kill_leftovers(marker)


def project(folder: Path) -> Path:
    folder.mkdir()
    (folder / "app.py").write_text("def main():\n    return 42\n")
    for args in (("init", "-q", "-b", "main"), ("config", "user.name", "Test"), ("config", "user.email", "t@example.com"),
                 ("config", "commit.gpgsign", "false"), ("add", "-A"), ("commit", "-q", "-m", "first")):
        subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True)
    return folder


def worktrees(folder: Path) -> list[str]:
    out = subprocess.run(["git", "worktree", "list", "--porcelain"], cwd=folder, check=True, capture_output=True,
                         text=True).stdout
    return [line[9:] for line in out.splitlines() if line.startswith("worktree ")]


def scripted_model(services) -> None:
    """
    The model answers by the marker in the last user message (several chats and sub-agents call it at once): the
    coding chat's three steps, each sub-agent's long command, the arena turn; any other request (a side question) a
    short text.
    """
    scripts = {
        "SUB-ONE": [[tool_call_chunk("run_shell", {"command": sleeper(SUB_ONE), "timeout_s": 600})]],
        "SUB-TWO": [[tool_call_chunk("run_shell", {"command": sleeper(SUB_TWO), "timeout_s": 600})]],
        "LOAD-CODING": [
            [tool_call_chunk("shell_session", {"action": "start", "name": "server", "command": sleeper(BACKGROUND)})],
            [tool_call_chunk("python_session", {"code": KERNEL_CODE})],
            [tool_call_chunk("delegate_parallel", {"tasks": [
                {"agent": "coder", "task": "SUB-ONE: run the slow check of app.py"},
                {"agent": "coder", "task": "SUB-TWO: run the slow lint of app.py"}]})]],
        "LOAD-ARENA": [[tool_call_chunk("arena", {"action": "run", "attempts": 2, "test_command": sleeper(ARENA),
                                                  "task": "ARENA-TASK: make main() return 43"})]],
    }

    def chat_stream(model, messages, tools=None, think=None, options=None):
        asked = [str(m.get("content")) for m in reversed(messages) if m.get("role") == "user"]
        marker = next((name for text in asked for name in scripts if name in text), None)   # the latest request
        analysis = str(messages[-1].get("content") or "").startswith(ANALYSIS)          # a side question
        script = scripts[marker].pop(0) if not analysis and marker and scripts[marker] else \
            [{"message": {"content": "Done."}, "done": True}]

        async def stream():
            for chunk in script:
                yield chunk
        return stream()

    services.ollama.chat_stream = chat_stream


def start(services, tmp_path, sandbox: str = "task"):
    """Both chats on their projects, the model scripted, every dialog answered "allow"."""
    offline_turns(services, [], tools=TOOLS)
    services.settings.agent.sandbox = sandbox
    scripted_model(services)
    services.settings.agent.harness_delegation = "off"
    services.settings.server.model_queue_scope = "users"         # one person's two chats run together
    chats = {}
    for name in ("coding", "arena"):
        folder = project(tmp_path / name)
        chats[name] = services.conversations.create_conversation(model=MODEL)["id"]
        services.conversations.update_conversation(chats[name], code_folder=str(folder))
    return ChatRunner(services), chats


async def read(services, stream, events: list) -> None:
    """Consumes a turn's stream until it ends, approving every dialog."""
    async for sse in stream:
        event = json.loads(sse[6:])
        events.append(event)
        if event["type"] == "permission_request":
            services.permissions.resolve(event["request_id"], "allow_once")


async def under_load(services, runner, chats) -> tuple[list[asyncio.Task], dict[str, list]]:
    """Both turns running, every long command alive. Returns the readers and the events read so far."""
    events: dict[str, list] = {"coding": [], "arena": []}
    readers = [asyncio.ensure_future(read(services, runner.stream_turn(request(
        f"LOAD-{name.upper()}: do the work", conversation_id=chats[name], full_access=True)), events[name]))
        for name in ("coding", "arena")]
    alive = await asyncio.to_thread(wait_until, lambda: all(live_processes(m) for m in MARKERS), 60)
    assert alive, ({m: live_processes(m) for m in MARKERS}, events)
    return readers, events


def kernel_pid(services, conversation_id: str) -> int:
    return services.kernels._kernels[conversation_id].process.pid


def running(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def consistent(services, conversation_id: str) -> None:
    rows = messages(services, conversation_id)
    calls = [call["id"] for m in rows if m["role"] == "assistant" for call in (m.get("tool_calls") or [])]
    results = [m["tool_call_id"] for m in rows if m["role"] == "tool"]
    assert sorted(calls) == sorted(results) and len(set(results)) == len(results)


@pytest.mark.parametrize("sandbox", ["task", "off"])
def test_a_shutdown_under_load_ends_every_process(services, isolated_settings, tmp_path, sandbox):
    runner, chats = start(services, tmp_path, sandbox)

    async def scenario():
        readers, events = await under_load(services, runner, chats)
        kernel = kernel_pid(services, chats["coding"])
        assert len(worktrees(tmp_path / "coding")) == 2 and len(worktrees(tmp_path / "arena")) == 2
        await shutdown_services(services, runner)                 # SIGTERM: the lifespan's shutdown
        await asyncio.wait(readers, timeout=30)
        assert all(reader.done() for reader in readers)
        return kernel, events

    kernel, events = asyncio.run(scenario())
    assert wait_until(lambda: not any(live_processes(m) for m in MARKERS) and not running(kernel), 20), \
        {m: live_processes(m) for m in MARKERS}
    assert worktrees(tmp_path / "coding") == [str(tmp_path / "coding")]           # the isolated sub-agent's copy
    assert worktrees(tmp_path / "arena") == [str(tmp_path / "arena")]             # the arena's copies
    services2, runner2, recovered = restart(isolated_settings)
    try:
        assert sorted(r["conversation_id"] for r in recovered) == sorted(chats.values())
        for conversation_id in chats.values():
            info = runner2.journal.interrupted(conversation_id)
            assert info["turn"] and info["reason"] == tj.REASON_SHUTDOWN
            consistent(services2, conversation_id)
        # the turn's own last action, not the call a sub-agent was running (turn_journal._nested_call)
        assert runner2.journal.interrupted(chats["coding"])["last_tool"] == {"name": "delegate_parallel", "done": False}
        assert runner2.journal.interrupted(chats["arena"])["last_tool"] == {"name": "arena", "done": False}
    finally:
        services2.database.close()


def test_a_user_stop_under_load_ends_the_turns_commands(services, tmp_path):
    runner, chats = start(services, tmp_path)

    async def scenario():
        readers, events = await under_load(services, runner, chats)
        kernel = kernel_pid(services, chats["coding"])
        for conversation_id in chats.values():
            await runner.stop_and_wait(conversation_id, 30)
        await asyncio.wait(readers, timeout=30)
        assert all(reader.done() for reader in readers)
        turns_ended = await asyncio.to_thread(
            wait_until, lambda: not any(live_processes(m) for m in (SUB_ONE, SUB_TWO, ARENA)), 20)
        chat_kept = live_processes(BACKGROUND) != [] and live_processes(KERNEL_CHILD) != [] and running(kernel)
        await shutdown_services(services, runner)                 # the end of the test: the engine stops
        return turns_ended, chat_kept, kernel, events

    turns_ended, chat_kept, kernel, events = asyncio.run(scenario())
    assert turns_ended, {m: live_processes(m) for m in MARKERS}
    assert chat_kept                                              # the chat's terminal and Python session stay
    assert wait_until(lambda: not any(live_processes(m) for m in MARKERS) and not running(kernel), 20)
    assert worktrees(tmp_path / "coding") == [str(tmp_path / "coding")]
    assert worktrees(tmp_path / "arena") == [str(tmp_path / "arena")]
    assert all(events[name][-1]["type"] == "done" for name in events), {n: e[-2:] for n, e in events.items()}
    assert journal_rows_after_close(services) == []                  # a user's Stop: nothing to resume


def journal_rows_after_close(services) -> list:
    """The journal read from the database file once the engine closed it."""
    connection = sqlite3.connect(services.settings.paths.database_file)
    try:
        return connection.execute("SELECT id FROM turn_journal WHERE kind = 'turn'").fetchall()
    finally:
        connection.close()
