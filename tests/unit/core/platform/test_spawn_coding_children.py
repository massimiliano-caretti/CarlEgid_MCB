"""
PERF1: the coding agent's children start off the event loop (core/platform/spawn.start), never by uvloop's fork of
the whole engine on the loop's thread (about 40 ms of stall each at 1 GB, measured 8 December): the chat's persistent
shell, its background processes, an external harness's executor, the probes' local executor and the Python kernel.
asyncio's own create_subprocess_exec / _shell are made to fail here, so a path that goes back to them fails the test.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the thread start is POSIX only (Windows keeps asyncio's)")


@pytest.fixture
def no_loop_fork(monkeypatch):
    async def refused(*args, **kwargs):
        raise AssertionError("a coding child was started by asyncio on the loop, not by spawn.start")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", refused)
    monkeypatch.setattr(asyncio, "create_subprocess_shell", refused)


def test_the_persistent_shell_and_a_background_process_start_off_the_loop(no_loop_fork, tmp_path):
    from engine.coding.workspace.shell_sessions import ShellSession, ShellSessionManager

    async def scenario():
        session = await ShellSession.start(tmp_path)
        try:
            ran = await session.run("cd /; echo $((6*7))", 30)
            again = await session.run("pwd", 30)              # the shell persists: the folder it moved to
        finally:
            await session.close()
        manager = ShellSessionManager()
        process = await manager.start_background("chat", "job", "echo from-background; exit 4", tmp_path,
                                                 tmp_path / "logs")
        code = await asyncio.wait_for(process.process.wait(), 10)
        return ran, again, session.alive, code, process.process.returncode, process.log_path.read_text()
    ran, again, alive, code, returncode, log = asyncio.run(scenario())
    assert ran[:2] == (0, "42") and again[:2] == (0, "/") and alive is False
    assert code == returncode == 4 and log.strip() == "from-background"


def test_a_harness_and_the_probes_run_their_child_off_the_loop(no_loop_fork, tmp_path):
    from engine.coding.assist.probes.runner.execution import local_executor
    from engine.coding.harnesses.runner import plain_executor

    lines: list[str] = []

    async def on_line(line):
        lines.append(line)

    async def scenario():
        harness = await plain_executor(on_line)([sys.executable, "-c", "print('a'); print('b'); raise SystemExit(2)"],
                                                tmp_path, {"X": "1"}, 30)
        slow = await plain_executor()([sys.executable, "-c", "import time; time.sleep(30)"], tmp_path, {}, 0.3)
        probe = await local_executor([sys.executable, "-c", "import os; print(os.environ['P'])"], tmp_path, 30,
                                     {"P": "probe"})
        return harness, slow, probe
    harness, slow, probe = asyncio.run(scenario())
    assert harness == (2, "a\nb\n", False) and lines == ["a", "b"]
    assert slow[0] == -9 and slow[2] is True                   # the time limit kills the group, as before
    assert probe == (0, "probe\n")


def test_the_python_kernel_starts_off_the_loop(no_loop_fork, monkeypatch, tmp_path):
    from engine.tools.code import python_session

    seen = {}

    async def start(*argv, **kwargs):
        seen.update(argv=argv, kwargs=kwargs)
        return SimpleNamespace(returncode=None)
    monkeypatch.setattr(python_session, "sandbox_prefix", lambda *args, **kwargs: [])
    monkeypatch.setattr(python_session.spawn, "start", start)
    asyncio.run(python_session.KernelManager()._start("chat", Path(sys.executable), tmp_path, "workspace"))
    assert seen["argv"][:2] == (sys.executable, str(python_session.KERNEL_SCRIPT))
    assert seen["kwargs"]["limit"] == python_session.REPLY_LIMIT_BYTES and seen["kwargs"]["start_new_session"]


def test_a_remote_command_and_a_project_setup_step_start_off_the_loop(no_loop_fork, tmp_path):
    """The ssh client of every remote command (coding/remote/transport.py) and an environment's setup command."""
    from engine.coding.remote.address import RemoteAddress
    from engine.coding.remote.transport import SystemSshTransport
    from engine.sandbox.environments.setup import process_runner

    transport = SystemSshTransport(RemoteAddress("build", "/srv/app", "max", 22), SimpleNamespace(), [], None)
    log = tmp_path / "setup" / "log.txt"

    async def scenario():
        fed = await transport._exec(["sh", "-c", "tr a-z A-Z; echo err >&2; exit 3"], b"remote", 30, 1000)
        cut = await transport._exec(["sh", "-c", "printf 0123456789"], None, 30, 4)
        setup = await process_runner(["sh", "-c", "echo installed"], tmp_path, dict(os.environ), 30, log)
        late = await process_runner(["sh", "-c", "sleep 30"], tmp_path, dict(os.environ), 0.3, log)
        return fed, cut, setup, late
    fed, cut, setup, late = asyncio.run(scenario())
    assert (fed.exit_status, fed.stdout, fed.stderr, fed.truncated) == (3, b"REMOTE", b"err\n", False)
    assert cut.stdout == b"0123" and cut.truncated is True
    assert setup == 0 and late == -1 and "installed" in log.read_text() and "setup stopped" in log.read_text()


def test_the_app_check_browser_starts_off_the_loop(no_loop_fork, monkeypatch):
    from engine.coding.verification.app_check import browser
    from engine.tools.web import headless_browser

    started = []

    async def start(*argv, **kwargs):
        started.append(argv)
        raise browser.BrowserUnavailable("stopped here: only the start is checked")
    monkeypatch.setattr(browser.spawn, "start", start)
    monkeypatch.setattr(headless_browser, "find_browser", lambda: "/usr/bin/chromium")
    monkeypatch.setattr(headless_browser, "browser_command", lambda program, flags, readable: [program, *flags])
    with pytest.raises(browser.BrowserUnavailable, match="stopped here"):
        asyncio.run(browser.inspect_page("http://127.0.0.1:1/", timeout_s=5))
    assert started and started[0][0] == "/usr/bin/chromium" and started[0][-1] == "about:blank"
