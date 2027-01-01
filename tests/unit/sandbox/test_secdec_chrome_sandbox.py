"""
Headless Chrome turns its own sandbox off (--no-sandbox) only inside bubblewrap; elsewhere (Windows, macOS, Linux
without bubblewrap, safety.headless_browser_bwrap: false) it keeps its own sandbox.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.web import headless_browser


def _settings(on=True):
    return SimpleNamespace(safety=SimpleNamespace(headless_browser_bwrap=on))


@pytest.fixture()
def linux_bwrap(monkeypatch):
    monkeypatch.setattr(headless_browser.sys, "platform", "linux")
    monkeypatch.setattr("engine.sandbox.core.detection.bwrap_works", lambda: True)
    monkeypatch.setattr("engine.sandbox.core.detection.bwrap_path", lambda: "/usr/bin/bwrap")
    # the launcher (Landlock scope, SBX-IPC-2: tests/unit/sandbox/core/test_ipc_scope.py) left out: bwrap itself
    monkeypatch.setattr("engine.sandbox.core.seccomp.launcher", lambda bwrap, enabled=True: bwrap)


def test_no_sandbox_flag_only_inside_bubblewrap(linux_bwrap, tmp_path):
    command = headless_browser.browser_command("/usr/bin/chrome", ["--headless=new"], [tmp_path], _settings())
    assert command[0] == "/usr/bin/bwrap" and "--no-sandbox" in command
    assert command.index("/usr/bin/chrome") < command.index("--no-sandbox")
    bind = command.index("--bind")
    assert command[bind + 1] == str(tmp_path.resolve())
    assert "--die-with-parent" in command and "--unshare-pid" in command
    home = str(Path.home().resolve())
    assert command[command.index(home) - 1] == "--tmpfs"                 # HOME hidden
    assert command.index("--tmpfs") < bind                              # the writable folder is bound after the tmpfs


@pytest.mark.parametrize("platform, bwrap, on", [("win32", True, True), ("darwin", True, True),
                                                 ("linux", False, True), ("linux", True, False)])
def test_chrome_keeps_its_own_sandbox_elsewhere(monkeypatch, tmp_path, platform, bwrap, on):
    monkeypatch.setattr(headless_browser.sys, "platform", platform)
    monkeypatch.setattr("engine.sandbox.core.detection.bwrap_works", lambda: bwrap)
    command = headless_browser.browser_command("chrome", ["--headless=new"], [tmp_path], _settings(on))
    assert command == ["chrome", "--headless=new"] and "--no-sandbox" not in command


def _capture(monkeypatch):
    seen = {}

    class Process:
        pid = 1
        returncode = 0

        async def communicate(self):
            return b"<html></html>", b""

        async def wait(self):
            return 0

    async def fake_exec(*argv, **kwargs):
        seen["argv"] = list(argv)
        return Process()

    monkeypatch.setattr(headless_browser.spawn, "start", fake_exec)           # started off the loop (PERF1)
    monkeypatch.setattr(headless_browser, "find_browser", lambda: "/usr/bin/chrome")

    async def reachable(url, **_):                     # no DNS in the tests: the address guard has its own tests
        return None

    monkeypatch.setattr("engine.security.guards.url_guard.url_problem", reachable)
    return seen


def test_page_reads_never_pass_no_sandbox_without_bubblewrap(monkeypatch):
    monkeypatch.setattr(headless_browser, "_bwrap_wanted", lambda settings=None: False)
    seen = _capture(monkeypatch)
    asyncio.run(headless_browser.dump_rendered_dom("https://example.org"))
    assert seen["argv"][0] == "/usr/bin/chrome" and "--no-sandbox" not in seen["argv"]
    assert seen["argv"][-1] == "https://example.org"                     # the address stays last


def test_page_reads_inside_bubblewrap_bind_the_screenshot_folder(linux_bwrap, monkeypatch, tmp_path):
    monkeypatch.setattr("engine.core.settings.loading.get_settings", lambda: _settings(True))
    seen = _capture(monkeypatch)
    target = tmp_path / "out" / "shot.png"
    with pytest.raises(RuntimeError):                                    # the fake run writes no picture
        asyncio.run(headless_browser.capture_screenshot("https://example.org", target))
    argv = seen["argv"]
    assert argv[0] == "/usr/bin/bwrap" and "--no-sandbox" in argv and argv[-1] == "https://example.org"
    assert str(target.parent.resolve()) in argv


def test_app_check_uses_the_same_rule(monkeypatch):
    import inspect

    from engine.coding.verification import app_check

    source = inspect.getsource(app_check.inspect_page)
    assert "browser_command(" in source and '"--no-sandbox"' not in source


def test_2026_10_29_the_browser_refuses_carlegid_s_own_api_and_link_local(monkeypatch):
    seen = {}

    async def fake_exec(*argv, **kwargs):              # never reached: refused before the browser starts
        seen["argv"] = argv

    monkeypatch.setattr(headless_browser.spawn, "start", fake_exec)           # started off the loop (PERF1)
    monkeypatch.setattr(headless_browser, "find_browser", lambda: "/usr/bin/chrome")
    for url in ("http://127.0.0.1:8780/api/chat-active", "http://169.254.169.254/latest/meta-data"):
        with pytest.raises(RuntimeError):
            asyncio.run(headless_browser.dump_rendered_dom(url))
    assert not seen
