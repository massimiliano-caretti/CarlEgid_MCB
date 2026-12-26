"""
run_shell's background commands (engine/tools/code/background_commands.py, agent.background_commands): a long-lived
line (server, watcher) after a first look, any other line still running at its time limit, goes on in the background
in the sandbox it started in, as a named background process of the chat terminal; off = refused / stopped as before.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.tools.code import background_commands as bg
from engine.tools.code import execution
from engine.tools.code.execution import RunShellTool


@pytest.mark.parametrize("command", [
    "npm run dev", "cd web && uvicorn app:app --reload", "python -m http.server 8000", "tail -f logs/app.log",
    "tail -n 20 -F server.log", "journalctl --user -f", "docker compose up", "nodemon index.js", "tsc --watch",
    "cargo watch -x run", "watch -n 2 ls", "npx vite"])
def test_long_lived_lines_are_recognised(command):
    assert bg.long_lived(command, None)


@pytest.mark.parametrize("command", [
    "tail -n 50 logs/app.log", "grep -w foo src", "npm run build", "docker compose up -d", "nohup npm run dev &",
    "uvicorn app:app &", "pytest -q", "echo tail -f is a watcher", "pip install watchdog"])
def test_other_lines_are_not(command):
    assert not bg.long_lived(command, None)


def _context(services, tmp_path, **extra):
    from engine.tools.framework.base import ToolContext

    async def emit(_):
        return None

    return ToolContext(services=services, conversation_id="c1", emit=emit, model_name="m", project_root=tmp_path,
                       user_id="u1", **extra)


def _on(services, monkeypatch, **settings):
    agent = services.settings.agent
    monkeypatch.setattr(agent, "background_commands", True)
    monkeypatch.setattr(agent, "background_commands_first_look_s", 1.0)
    for key, value in settings.items():
        monkeypatch.setattr(agent, key, value)
    monkeypatch.setattr(execution, "MIN_CALL_TIMEOUT_S", 0.5)


async def _until(test, seconds=10.0):
    for _ in range(int(seconds / 0.05)):
        if test():
            return True
        await asyncio.sleep(0.05)
    return False


SLOW = "echo first; sleep 1.5; echo second; sleep 30"


def test_off_a_command_at_its_limit_is_stopped_as_before(services, tmp_path, monkeypatch):
    monkeypatch.setattr(execution, "MIN_CALL_TIMEOUT_S", 0.5)

    async def main():
        result = await RunShellTool().run({"command": SLOW, "timeout_s": 0.5}, _context(services, tmp_path))
        return result, dict(services.shells.background("c1"))
    result, processes = asyncio.run(main())
    assert "Timed out after" in result.output and "Running in the background" not in result.output
    assert processes == {}


def test_a_command_at_its_limit_goes_on_in_the_background(services, tmp_path, monkeypatch):
    _on(services, monkeypatch)
    from engine.tools.code.shell_session import ShellSessionTool

    async def main():
        context = _context(services, tmp_path, active_tools=["run_shell"])
        result = await RunShellTool().run({"command": SLOW, "timeout_s": 0.5}, context)
        name = result.output.split(" as ", 1)[1].split(" ", 1)[0]
        entry = services.shells.background("c1")[name]
        tasks = [t for t in services.background_tasks.tasks("c1") if t.label == name]
        grown = await _until(lambda: "second" in entry.log_path.read_text())
        logs = await ShellSessionTool().run({"action": "logs", "name": name}, context)
        stopped = await ShellSessionTool().run({"action": "stop", "name": name}, context)
        await _until(lambda: entry.process.returncode is not None)
        return result, name, entry, tasks, grown, logs, stopped
    result, name, entry, tasks, grown, logs, stopped = asyncio.run(main())
    assert result.ok and result.output.startswith(f"Running in the background as {name} (PID ")
    assert "time limit" in result.output and "first" in result.output.split("--- output so far ---")[1]
    assert f"shell_session action=stop name={name}" in result.output and str(entry.log_path) in result.output
    assert result.enable_tools == ["shell_session"]            # the turn lacked it: offered for the next steps
    assert name.startswith(bg.PREFIX) and entry.log_path.name == f"{name}.log" and entry.log_path.parent.name == "logs"
    assert len(tasks) == 1 and tasks[0].user_id == "u1"
    assert grown and "second" in logs.output and stopped.ok
    assert entry.process.returncode is not None                  # stopped: the whole group


def test_a_watcher_goes_to_the_background_after_its_first_look(services, tmp_path, monkeypatch):
    _on(services, monkeypatch)
    (tmp_path / "app.log").write_text("ready\n")

    async def main():
        context = _context(services, tmp_path)
        started = asyncio.get_running_loop().time()
        # polling: with the system's file watches used up (an editor on a big project) a plain tail -f cannot start
        result = await RunShellTool().run({"command": "tail ---disable-inotify -f app.log"}, context)
        took = asyncio.get_running_loop().time() - started
        stopped = await bg.stop_for_chat(services.shells, "c1")  # its project closed
        return result, took, stopped, dict(services.shells.background("c1"))
    result, took, stopped, left = asyncio.run(main())
    assert "a long-lived command, still running after 1 s" in result.output and "ready" in result.output
    assert took < 8 and stopped == 1 and left == {}


def test_beyond_the_per_user_cap_it_is_stopped_as_before_with_a_note(services, tmp_path, monkeypatch):
    _on(services, monkeypatch, background_commands_max=1)

    async def main():
        context = _context(services, tmp_path)
        first = await RunShellTool().run({"command": "sleep 30", "timeout_s": 0.5}, context)
        second = await RunShellTool().run({"command": "sleep 30", "timeout_s": 0.5}, context)
        refused = await RunShellTool().prepare({"command": "flask run"}, context)
        await services.shells.shutdown()                         # engine stop: every background process ends
        return first, second, refused, dict(services.shells.background("c1"))
    first, second, refused, left = asyncio.run(main())
    assert first.output.startswith("Running in the background")
    assert "Timed out after" in second.output and "not moved to the background: 1 background commands" in second.output
    assert "shell_session action=start" in refused and left == {}


def test_a_server_line_is_not_refused_when_on(services, tmp_path, monkeypatch):
    context = _context(services, tmp_path)
    assert "Not run" in asyncio.run(RunShellTool().prepare({"command": "flask run"}, context))
    _on(services, monkeypatch)
    assert asyncio.run(RunShellTool().prepare({"command": "flask run"}, context)) == ""
    assert asyncio.run(RunShellTool().prepare({"command": "flask run"}, _context(services, tmp_path, restricted=True)))


def test_its_lifetime_and_its_log_are_bounded(services, tmp_path, monkeypatch):
    _on(services, monkeypatch, background_commands_max_minutes=0.02, background_commands_log_mb=0.0002)

    async def main():
        context = _context(services, tmp_path)
        result = await RunShellTool().run({"command": "yes line | head -c 100000; sleep 60", "timeout_s": 0.5}, context)
        name = result.output.split(" as ", 1)[1].split(" ", 1)[0]
        entry = services.shells.background("c1")[name]
        ended = await _until(lambda: entry.process.returncode is not None, 8)
        await asyncio.sleep(0.2)
        return entry, ended
    entry, ended = asyncio.run(main())
    text = entry.log_path.read_text()
    assert ended and "stopped after 0.02 minutes" in text
    assert "size limit" in text and len(text) < 2000


def test_the_prepare_of_a_bare_context_is_unchanged(tmp_path):
    context = SimpleNamespace(code_root=tmp_path, project_root=tmp_path, workspace=tmp_path)
    assert bg.launch(SimpleNamespace(services=None), "npm run dev", None) is None
    assert "shell_session action=start" in asyncio.run(RunShellTool().prepare({"command": "npm run dev"}, context))
