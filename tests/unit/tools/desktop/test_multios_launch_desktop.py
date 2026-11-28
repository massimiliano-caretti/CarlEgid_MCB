"""
CarlEgid on Linux, Windows and macOS: the Python launcher (engine/launch.py), the desktop-control backends
(engine/tools/desktop/backends.py), the doctor's platform row and the PowerShell marker of the shell sessions.
Windows and macOS are simulated (sys.platform patched); no process of CarlEgid is started.
"""

from __future__ import annotations

import asyncio
import importlib.machinery
import os
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core.platform import os_support
from engine.core.platform.os_support import Shell


@pytest.fixture(autouse=True)
def fresh_cache():
    os_support.clear_cache()
    yield
    os_support.clear_cache()


def as_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os_support.shutil, "which", lambda name, *a, **k: None)
    os_support.clear_cache()


# ---------------------------------------------------------------------------
# Launcher
# ---------------------------------------------------------------------------

@pytest.fixture
def config(tmp_path):
    return {"paths": {"data_dir": str(tmp_path / "data")}, "server": {"engine_port": 18770, "interface_port": 18771}}


def test_launcher_configuration(tmp_path, monkeypatch, config):
    from engine import launch

    assert launch.data_dir(config) == tmp_path / "data"
    assert launch.data_dir({}) == launch.PROJECT_DIR / "data"
    assert launch.interface_url(config) == "http://127.0.0.1:18771"
    assert launch.health_url(config) == "http://127.0.0.1:18770/api/health"
    lan = {"server": {"lan_access": True}}
    assert launch.scheme(lan) == "https" and launch.scheme({"server": {"lan_access": True, "https": False}}) == "http"
    settings = tmp_path / "staging.yaml"
    settings.write_text("server:\n  interface_port: 9999\n", encoding="utf-8")
    monkeypatch.setenv("CARLEGID_CONFIG", str(settings))
    assert launch.config_file() == settings and launch.interface_url(launch.load_config()) == "http://127.0.0.1:9999"


def test_launcher_project_dir_is_the_repository_root(monkeypatch):
    """The folder the launcher starts from holds the versioned config, the interface and the engine package."""
    from engine import launch

    monkeypatch.delenv("CARLEGID_CONFIG", raising=False)
    root = Path(__file__).resolve().parents[4]
    assert launch.PROJECT_DIR == root
    assert launch.config_file() == root / "config" / "settings.yaml" and launch.config_file().is_file()
    assert (launch.PROJECT_DIR / "interface" / "serve_interface.py").is_file()
    assert (launch.PROJECT_DIR / "engine" / "main.py").is_file()


def test_launcher_start_writes_the_pid_and_never_starts_twice(monkeypatch, config):
    from engine import launch

    started = []

    class FakePopen:
        def __init__(self, argv, **kwargs):
            started.append((argv, kwargs))
            self.pid = 4242
    monkeypatch.setattr(launch.subprocess, "Popen", FakePopen)
    text = launch.start_process(config, "engine")
    argv, options = started[0]
    assert argv == [sys.executable, "-m", "engine.main"] and options["cwd"] == launch.PROJECT_DIR
    assert options["start_new_session"] is True                                # Linux / macOS: own session
    assert launch.read_pid(config, "engine") == 4242 and "started (PID 4242)" in text
    monkeypatch.setattr(launch, "is_carlegid_process", lambda name, pid: True)
    assert "already running" in launch.start_process(config, "engine") and len(started) == 1
    as_windows(monkeypatch)
    monkeypatch.setattr(launch, "is_carlegid_process", lambda name, pid: False)
    launch.start_process(config, "interface")
    assert started[1][0] == [sys.executable, "interface/serve_interface.py"]
    assert "creationflags" in started[1][1] and "start_new_session" not in started[1][1]


def test_launcher_recognises_only_its_own_processes(monkeypatch):
    from engine import launch

    monkeypatch.setattr(os_support, "pid_alive", lambda pid: True)
    monkeypatch.setattr(os_support, "process_cmdline", lambda pid: ["python", "-m", "engine.main"])
    assert launch.is_carlegid_process("engine", 10) and not launch.is_carlegid_process("interface", 10)
    monkeypatch.setattr(os_support, "process_cmdline", lambda pid: None)    # Windows without psutil: alive is enough
    assert launch.is_carlegid_process("interface", 10)
    monkeypatch.setattr(os_support, "pid_alive", lambda pid: False)
    assert not launch.is_carlegid_process("engine", 10) and not launch.is_carlegid_process("engine", None)


def test_launcher_stop(monkeypatch, config):
    from engine import launch

    path = launch.pid_file(config, "engine")
    path.parent.mkdir(parents=True)
    path.write_text("999999")
    monkeypatch.setattr(os_support, "pid_alive", lambda pid: False)
    assert launch.stop_process(config, "engine", 1) == "engine was not running" and not path.exists()
    # alive but another program now: left alone, the stale PID file removed
    path.write_text("4243")
    monkeypatch.setattr(os_support, "pid_alive", lambda pid: True)
    monkeypatch.setattr(os_support, "process_cmdline", lambda pid: ["/usr/bin/vim"])
    monkeypatch.setattr(os, "kill", lambda *a: pytest.fail("never signal another program"))
    assert "belongs to another process" in launch.stop_process(config, "engine", 1) and not path.exists()
    # ours: SIGTERM on POSIX, taskkill on Windows
    path.write_text("4244")
    monkeypatch.setattr(os_support, "process_cmdline", lambda pid: ["python", "-m", "engine.main"])
    alive = {"value": True}
    monkeypatch.setattr(os_support, "pid_alive", lambda pid: alive["value"])
    signals = []

    def kill(pid, sig):
        signals.append((pid, sig))
        alive["value"] = False
    monkeypatch.setattr(os, "kill", kill)
    assert launch.stop_process(config, "engine", 1) == "engine stopped" and signals == [(4244, 15)]
    as_windows(monkeypatch)
    path.write_text("4245")
    alive["value"] = True
    killed = []
    monkeypatch.setattr(os_support, "kill_tree", lambda pid, force=True: killed.append(pid) or alive.update(value=False))
    assert launch.stop_process(config, "engine", 1) == "engine stopped" and killed == [4245]


def test_launcher_app_window_per_os(monkeypatch, tmp_path):
    from engine import launch

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(launch.shutil, "which", lambda name: "/usr/bin/chromium" if name == "chromium" else None)
    assert launch.app_browser_command("http://x") == ["/usr/bin/chromium", "--app=http://x", "--class=carlegid"]
    as_windows(monkeypatch)
    edge = tmp_path / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    edge.parent.mkdir(parents=True)
    edge.write_text("")
    for name in ("ProgramFiles", "LOCALAPPDATA"):
        monkeypatch.setenv(name, str(tmp_path / "none"))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path))
    assert launch.app_browser_command("http://x") == [str(edge), "--app=http://x"]
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(launch, "APP_BROWSERS", {**launch.APP_BROWSERS, "macos": (str(tmp_path / "Chromium.app"),)})
    assert launch.app_browser_command("http://x") is None
    (tmp_path / "Chromium.app").mkdir()
    assert launch.app_browser_command("http://x") == ["open", "-na", str(tmp_path / "Chromium.app"), "--args",
                                                      "--app=http://x"]


def test_launcher_status_and_main(monkeypatch, config, capsys):
    from engine import launch

    monkeypatch.setattr(launch, "load_config", lambda path=None: config)
    monkeypatch.setattr(launch, "is_carlegid_process", lambda name, pid: False)
    assert launch.main(["status"]) == 1
    out = capsys.readouterr().out
    assert "engine: not running" in out and "http://127.0.0.1:18771" in out
    with pytest.raises(SystemExit):
        launch.main(["reboot"])


def test_wrapper_scripts_exist_and_call_the_launcher():
    root = Path(__file__).resolve().parents[4] / "scripts" / "launch"
    ps1 = (root / "windows" / "carlegid.ps1").read_text(encoding="utf-8")
    assert "-m\", \"engine.launch\"" in ps1 and "chatbot_llm" in ps1
    for name in ("start", "stop", "open"):
        text = (root / "windows" / f"{name}_carlegid.cmd").read_bytes()
        assert b"carlegid.ps1\" " + name.encode() in text and b"\r\n" in text
    command = root / "macos" / "CarlEgid.command"
    assert os.access(command, os.X_OK) and "-m engine.launch" in command.read_text(encoding="utf-8")
    assert "WScript.Shell" in (root.parent / "install" / "windows" / "install_shortcuts.ps1").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Desktop control
# ---------------------------------------------------------------------------

def test_desktop_tools_on_linux_call_xdotool_as_before(monkeypatch):
    from engine.tools.desktop import control as desktop_tools

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    calls = []

    async def fake(*args, timeout_s=desktop_tools.XDOTOOL_TIMEOUT_S):
        calls.append((args, timeout_s))
        return 0, ""
    monkeypatch.setattr(desktop_tools, "run_xdotool", fake)
    context = SimpleNamespace()
    asyncio.run(desktop_tools.MouseClickTool().run({"x": 10, "y": 20, "button": "right", "double": True}, context))
    asyncio.run(desktop_tools.KeyboardTypeTool().run({"text": "ab"}, context))
    asyncio.run(desktop_tools.KeyboardKeyTool().run({"keys": "ctrl+s"}, context))
    assert calls == [
        (("mousemove", "10", "20", "click", "--repeat", "2", "3"), desktop_tools.XDOTOOL_TIMEOUT_S),
        (("type", "--delay", "20", "--", "ab"), desktop_tools.XDOTOOL_TIMEOUT_S + 2 * 20 / 1000),
        (("key", "--", "ctrl+s"), desktop_tools.XDOTOOL_TIMEOUT_S)]


def test_desktop_backend_choice(monkeypatch):
    from engine.tools.desktop import backends

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setattr(backends.shutil, "which", lambda name: "/usr/bin/ydotool" if name == "ydotool" else None)
    assert backends.desktop_backend() == backends.YDOTOOL
    monkeypatch.setattr(backends.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert backends.desktop_backend() == backends.XDOTOOL                   # xdotool installed: unchanged
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "pyautogui", None)
    assert backends.desktop_backend() == ""
    assert "pyautogui" in backends.missing_text()
    monkeypatch.setattr(sys, "platform", "darwin")
    assert "Accessibility" in backends.missing_text() and "Screen Recording" in backends.missing_text()


def test_ydotool_and_pyautogui_translations(monkeypatch):
    from engine.tools.desktop import backends

    assert backends.ydotool_key_codes("ctrl+s") == ["29:1", "31:1", "31:0", "29:0"]
    assert backends.ydotool_key_codes("alt+Tab") == ["56:1", "15:1", "15:0", "56:0"]
    assert backends.ydotool_key_codes("F12") == ["88:1", "88:0"] and backends.ydotool_key_codes("0") == ["11:1", "11:0"]
    assert backends.ydotool_key_codes("ctrl+unknownkey") is None
    monkeypatch.setattr(sys, "platform", "win32")
    assert backends.pyautogui_keys("ctrl+Return") == ["ctrl", "enter"] and backends.pyautogui_keys("super") == ["win"]
    monkeypatch.setattr(sys, "platform", "darwin")
    assert backends.pyautogui_keys("super+space") == ["command", "space"]


def test_pyautogui_backend_on_windows(monkeypatch):
    from engine.tools.desktop import backends
    from engine.tools.desktop import control as desktop_tools

    actions = []
    fake = types.ModuleType("pyautogui")
    fake.__spec__ = importlib.machinery.ModuleSpec("pyautogui", None)
    fake.click = lambda **kwargs: actions.append(("click", kwargs))
    fake.write = lambda text, interval: actions.append(("write", text, interval))
    fake.hotkey = lambda *keys: actions.append(("hotkey", keys))
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    monkeypatch.setattr(sys, "platform", "win32")
    context = SimpleNamespace()
    result = asyncio.run(desktop_tools.MouseClickTool().run({"x": 5, "y": 6}, context))
    asyncio.run(desktop_tools.KeyboardTypeTool().run({"text": "ciao"}, context))
    asyncio.run(desktop_tools.KeyboardKeyTool().run({"keys": "ctrl+Return"}, context))
    assert result.ok and actions == [("click", {"x": 5, "y": 6, "clicks": 1, "button": "left"}),
                                     ("write", "ciao", 0.02), ("hotkey", ("ctrl", "enter"))]
    fake.click = lambda **kwargs: (_ for _ in ()).throw(RuntimeError("not trusted"))
    monkeypatch.setattr(sys, "platform", "darwin")
    failed = asyncio.run(desktop_tools.MouseClickTool().run({"x": 1, "y": 1}, context))
    assert not failed.ok and "Accessibility" in failed.output
    assert backends.desktop_backend() == backends.PYAUTOGUI


def test_desktop_without_backend_says_what_to_install(monkeypatch):
    from engine.tools.desktop import control as desktop_tools

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "pyautogui", None)
    result = asyncio.run(desktop_tools.KeyboardKeyTool().run({"keys": "ctrl+s"}, SimpleNamespace()))
    assert not result.ok and "pip install pyautogui" in result.output


# ---------------------------------------------------------------------------
# Doctor and shell sessions
# ---------------------------------------------------------------------------

def test_doctor_platform_row_only_off_linux(monkeypatch):
    from engine.maintenance import doctor

    monkeypatch.setattr(sys, "platform", "linux")
    assert doctor.platform_check() is None
    as_windows(monkeypatch)
    monkeypatch.setattr(os_support, "resolve_shell", lambda: Shell("powershell", "pwsh.exe", "PowerShell"))
    monkeypatch.setattr(os_support, "_psutil", lambda: None)
    monkeypatch.setitem(sys.modules, "pyautogui", None)
    row = doctor.platform_check()
    assert row["id"] == "platform" and row["status"] == doctor.WARN and "PowerShell" in row["detail"]
    assert "Git for Windows" in row["hint"] and "pip install psutil" in row["hint"]
    monkeypatch.setattr(os_support, "resolve_shell", lambda: Shell("bash", "C:\\Git\\bin\\bash.exe", "Git Bash"))
    monkeypatch.setattr(os_support, "_psutil", lambda: object())
    fake = types.ModuleType("pyautogui")
    fake.__spec__ = importlib.machinery.ModuleSpec("pyautogui", None)
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    assert doctor.platform_check()["status"] == doctor.OK


def test_powershell_session_marker(monkeypatch):
    from engine.coding.workspace import shell_sessions

    monkeypatch.setattr(shell_sessions, "resolve_shell", lambda: Shell("powershell", "pwsh.exe", "PowerShell"))
    written = []

    class Stdin:
        def write(self, data):
            written.append(data.decode())

        async def drain(self):
            pass

    class Stdout:
        def __init__(self):
            self.sent = False

        async def read(self, size):
            if self.sent:
                return b""
            self.sent = True
            token = written[0].split("'")[1]
            return f"output\n__CARLEGID_END_{token}__ 0 C:\\work\n".encode()

    process = SimpleNamespace(stdin=Stdin(), stdout=Stdout(), returncode=None, pid=1)
    session = shell_sessions.ShellSession(process)
    assert asyncio.run(session.run("Get-ChildItem", 5)) == (0, "output", "C:\\work")
    script = written[0]
    assert script.startswith("Get-ChildItem\n") and "Write-Output" in script and "printf" not in script
    assert "__CARLEGID_END_\" + '" in script                   # the marker is joined at run time, never echoed whole
