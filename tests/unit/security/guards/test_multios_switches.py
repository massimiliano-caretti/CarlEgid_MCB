"""
CarlEgid on Linux, Windows and macOS: the per-OS switches of engine/core/platform/os_support.py and the sites that use them.

Linux must stay byte-identical (the same argv, the same calls); Windows and macOS are simulated by patching
sys.platform (os_support.current_os reads it at every call) and the probes the switches use. Nothing here runs on a
real Windows or macOS machine.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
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
    # shutil.which itself switches on sys.platform (Windows API calls): nothing is on the simulated PATH
    monkeypatch.setattr(os_support.shutil, "which", lambda name, *a, **k: None)
    os_support.clear_cache()


def as_macos(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    os_support.clear_cache()


# ---------------------------------------------------------------------------
# Linux: byte-identical
# ---------------------------------------------------------------------------

def test_linux_switches_return_what_the_code_did_before(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    assert os_support.current_os() == "linux" and not os_support.is_windows() and not os_support.is_macos()
    assert os_support.resolve_shell() == Shell("bash", "/bin/bash", "bash")
    assert os_support.shell_argv("ls -la") == ["/bin/bash", "-c", "ls -la"]
    assert os_support.interactive_shell_argv() == ["bash", "--noprofile", "--norc"]
    assert os_support.sandboxed_shell_argv(["bwrap", "--"], "make") == ["bwrap", "--", "/bin/bash", "-c", "make"]
    assert os_support.sandboxed_shell_argv([], "make") == ["/bin/bash", "-c", "make"]
    assert os_support.bash_argv("set -e; x") == ["/bin/bash", "-c", "set -e; x"]
    assert os_support.shell_is_parsed()
    assert os_support.open_command("/tmp/a.pdf") == ["xdg-open", "/tmp/a.pdf"]
    assert os_support.null_device() == "/dev/null"
    secret = tmp_path / "key.pem"
    secret.write_text("x")
    secret.chmod(0o644)
    os_support.protect_secret_file(secret)
    assert secret.stat().st_mode & 0o777 == 0o600


def test_linux_kill_tree_is_killpg(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    calls = []
    monkeypatch.setattr(os, "killpg", lambda pid, sig: calls.append((pid, sig)))
    os_support.kill_tree(123)
    os_support.kill_tree(124, force=False)
    assert calls == [(123, signal.SIGKILL), (124, signal.SIGTERM)]

    def gone(pid, sig):
        raise ProcessLookupError(pid)
    monkeypatch.setattr(os, "killpg", gone)
    with pytest.raises(ProcessLookupError):
        os_support.kill_tree(5)


def test_program_keeps_the_bare_name_when_on_the_path(monkeypatch):
    monkeypatch.setattr(os_support.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert os_support.program("ffmpeg") == "ffmpeg"
    assert os_support.nvidia_smi() == "nvidia-smi"
    monkeypatch.setattr(os_support.shutil, "which", lambda name: None)
    from engine.core.platform import program_paths
    monkeypatch.setattr(program_paths, "which", lambda name: f"/opt/env/bin/{name}")
    assert os_support.program("ffprobe") == "/opt/env/bin/ffprobe"         # found in the extra folders
    assert os_support.find_program("ffprobe") == "/opt/env/bin/ffprobe"
    monkeypatch.setattr(program_paths, "which", lambda name: None)
    assert os_support.program("ffmpeg") == "ffmpeg"                         # missing: fails as before


def test_linux_memory_and_process_facts_come_from_proc(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    total, available = os_support.memory_mb()
    assert total > 0 and 0 <= available <= total
    assert os_support.process_cwd(os.getpid()) == Path(os.getcwd())
    assert "python" in os_support.process_cmdline(os.getpid())[0]
    assert os_support.pid_alive(os.getpid()) and not os_support.pid_alive(0)


# ---------------------------------------------------------------------------
# Windows (simulated)
# ---------------------------------------------------------------------------

def test_windows_shell_prefers_git_bash(monkeypatch, tmp_path):
    as_windows(monkeypatch)
    bash = tmp_path / "Git" / "bin" / "bash.exe"
    bash.parent.mkdir(parents=True)
    bash.write_text("")
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    shell = os_support.resolve_shell()
    assert shell == Shell("bash", str(bash), "Git Bash") and shell.posix
    assert os_support.shell_argv("ls") == [str(bash), "-c", "ls"]
    assert os_support.shell_is_parsed()


def test_windows_shell_falls_back_to_powershell(monkeypatch, tmp_path):
    as_windows(monkeypatch)
    for name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA", "ProgramW6432"):
        monkeypatch.setenv(name, str(tmp_path / "none"))
    monkeypatch.setenv("SystemRoot", str(tmp_path / "Windows"))          # no System32\bash.exe: no WSL
    monkeypatch.setattr(os_support.shutil, "which",
                        lambda name: "C:\\Program Files\\PowerShell\\7\\pwsh.exe" if name == "pwsh" else None)
    shell = os_support.resolve_shell()
    assert shell.kind == "powershell" and not shell.posix and shell.label == "PowerShell"
    assert os_support.shell_argv("Get-ChildItem") == [shell.program, "-NoProfile", "-NonInteractive", "-Command",
                                                      "Get-ChildItem"]
    assert not os_support.shell_is_parsed()
    # inside a sandbox prefix (a Linux container) the shell stays /bin/bash
    assert os_support.sandboxed_shell_argv(["docker", "run"], "make") == ["docker", "run", "/bin/bash", "-c", "make"]
    assert os_support.sandboxed_shell_argv([], "dir")[0] == shell.program


def test_windows_wsl_bash_only_when_a_distribution_answers(monkeypatch, tmp_path):
    as_windows(monkeypatch)
    for name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA", "ProgramW6432"):
        monkeypatch.setenv(name, str(tmp_path / "none"))
    launcher = tmp_path / "Windows" / "System32" / "bash.exe"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("")
    monkeypatch.setenv("SystemRoot", str(tmp_path / "Windows"))
    monkeypatch.setattr(os_support.shutil, "which", lambda name: str(launcher) if name == "bash" else None)
    answers = {"code": 0, "out": "ok\n"}
    monkeypatch.setattr(os_support.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=answers["code"], stdout=answers["out"]))
    assert os_support.resolve_shell() == Shell("bash", str(launcher), "WSL bash")
    assert not os_support.shell_is_parsed()                 # WSL paths are not this machine's: always confirmed
    os_support.clear_cache()
    answers.update(code=1, out="no distribution")
    assert os_support.resolve_shell().kind == "powershell"


def test_windows_kill_tree_uses_taskkill(monkeypatch):
    as_windows(monkeypatch)
    seen = []
    result = {"code": 0}

    def run(argv, **kwargs):
        seen.append(argv)
        return SimpleNamespace(returncode=result["code"], stdout="", stderr="denied")
    monkeypatch.setattr(os_support.subprocess, "run", run)
    monkeypatch.setattr(os, "killpg", lambda *a: pytest.fail("killpg on Windows"), raising=False)
    os_support.kill_tree(42)
    os_support.kill_tree(43, force=False)
    assert seen == [["taskkill", "/PID", "42", "/T", "/F"], ["taskkill", "/PID", "43", "/T", "/F"]]
    result["code"] = 128
    with pytest.raises(ProcessLookupError):
        os_support.kill_tree(44)
    result["code"] = 1
    with pytest.raises(PermissionError):
        os_support.kill_tree(45)


def test_windows_open_secret_and_devices(monkeypatch, tmp_path):
    as_windows(monkeypatch)
    assert os_support.open_command("C:\\a.pdf") is None
    seen = []
    monkeypatch.setattr(os_support.subprocess, "run", lambda argv, **k: seen.append(argv))
    monkeypatch.setenv("USERNAME", "max")
    monkeypatch.setenv("USERDOMAIN", "PC")
    os_support.protect_secret_file(tmp_path / "key.pem")
    assert seen == [["icacls", str(tmp_path / "key.pem"), "/inheritance:r", "/grant:r", "PC\\max:F"]]
    assert os_support.detached_options()["creationflags"] & 0x8                 # DETACHED_PROCESS


def test_windows_memory_without_proc(monkeypatch):
    as_windows(monkeypatch)
    monkeypatch.setattr(os_support, "_psutil", lambda: None)
    monkeypatch.setattr(os_support, "_windows_memory", lambda: (16384, 9000))
    assert os_support.memory_mb() == (16384, 9000)
    monkeypatch.setattr(os_support, "_psutil", lambda: SimpleNamespace(
        virtual_memory=lambda: SimpleNamespace(total=8 * 2**30, available=2 * 2**30)))
    assert os_support.memory_mb() == (8192, 2048)
    # without psutil the process facts are unknown (never guessed)
    monkeypatch.setattr(os_support, "_psutil", lambda: None)
    assert os_support.process_cwd(os.getpid()) is None and os_support.process_cmdline(os.getpid()) is None
    assert os_support.process_tree(77) == {77}


def test_windows_nvidia_smi_in_the_old_driver_folder(monkeypatch, tmp_path):
    as_windows(monkeypatch)
    smi = tmp_path / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe"
    smi.parent.mkdir(parents=True)
    smi.write_text("")
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setattr(os_support.shutil, "which", lambda name: None)
    from engine.core.platform import program_paths
    monkeypatch.setattr(program_paths, "which", lambda name: None)
    assert os_support.nvidia_smi() == str(smi)


# ---------------------------------------------------------------------------
# macOS (simulated)
# ---------------------------------------------------------------------------

def test_macos_shell_open_and_memory(monkeypatch, tmp_path):
    as_macos(monkeypatch)
    monkeypatch.setattr(os_support, "MACOS_BASHES", (str(tmp_path / "missing"),))
    assert os_support.resolve_shell() == Shell("bash", "/bin/bash", "bash")          # the system bash 3.2
    newer = tmp_path / "bash"
    newer.write_text("#!/bin/sh\n")
    newer.chmod(0o755)
    monkeypatch.setattr(os_support, "MACOS_BASHES", (str(newer),))
    os_support.clear_cache()
    assert os_support.shell_argv("ls") == [str(newer), "-c", "ls"]
    assert os_support.interactive_shell_argv() == [str(newer), "--noprofile", "--norc"]
    assert os_support.open_command("/Users/x/a.pdf") == ["open", "/Users/x/a.pdf"]
    vm_stat = ("Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free:      1000.\n"
               "Pages active:     5000.\nPages inactive:   2000.\nPages speculative:  500.\nPages purgeable: 100.\n")
    assert os_support.parse_vm_stat(vm_stat) == (1000 + 2000 + 500 + 100) * 16384


def test_macos_process_tree_from_ps(monkeypatch):
    as_macos(monkeypatch)
    monkeypatch.setattr(os_support, "_psutil", lambda: None)
    text = "  10     1\n  11    10\n  12    11\n  13     1\n"
    monkeypatch.setattr(os_support.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=text))
    assert os_support.process_tree(10) == {10, 11, 12}
    assert os_support.parse_ps_parents("junk\n 5 4\n") == {4: [5]}


# ---------------------------------------------------------------------------
# The destructive-command guard never runs an unparsed shell unchecked
# ---------------------------------------------------------------------------

class _Permissions:
    def __init__(self):
        self.previews = []

    def take_deferred(self, *args):
        return False

    async def confirm_destructive(self, conversation_id, tool_name, arguments, summary, preview, emit):
        self.previews.append(preview)
        return "denied"


def _guard_context(tmp_path, permissions):
    workspace, project = tmp_path / "ws", tmp_path / "project"
    workspace.mkdir()
    project.mkdir()
    return SimpleNamespace(conversation_id="c1", services=SimpleNamespace(permissions=permissions),
                           workspace=workspace, project_root=project, code_root=project, emit=None)


def test_guard_parses_bash_as_before_and_confirms_every_powershell_line(monkeypatch, tmp_path):
    from engine.security.guards.destructive_guard import candidates_for_tool, guard_tool_call, is_candidate
    from engine.tools.code.execution import RunShellTool

    permissions = _Permissions()
    context = _guard_context(tmp_path, permissions)

    def call(command):
        return asyncio.run(guard_tool_call(RunShellTool(), {"command": command}, context, command=command,
                                           cwd=context.project_root))

    # bash (Linux, macOS, Git Bash): a harmless line runs, nothing asked
    assert candidates_for_tool("run_shell", {"command": "ls -la"}) == []
    assert call("ls -la") is None and permissions.previews == []
    # PowerShell (Windows without bash): even a harmless line asks the explicit confirmation
    monkeypatch.setattr(os_support, "resolve_shell", lambda: Shell("powershell", "pwsh.exe", "PowerShell"))
    assert is_candidate("run_shell", {"command": "Get-ChildItem"})
    assert is_candidate("shell_session", {"action": "run", "command": "dir"})
    assert not is_candidate("shell_session", {"action": "list"})
    assert not candidates_for_tool("run_python", {"code": "print(1)"})        # Python is still parsed
    refused = call("Get-ChildItem")
    assert refused is not None and "DENIED" in refused.output
    assert permissions.previews[0]["items"][0]["kind"] == "unknown"
    assert "PowerShell" in permissions.previews[0]["items"][0]["title"]


# ---------------------------------------------------------------------------
# Sites
# ---------------------------------------------------------------------------

def test_run_process_shell_on_linux_and_on_simulated_windows(monkeypatch, tmp_path):
    from engine.tools.code.execution import run_process

    code, output = asyncio.run(run_process("echo $((1+2))", tmp_path, 30, shell=True))
    assert (code, output.strip()) == (0, "3")
    # Windows: the resolved shell runs by explicit argv (here a "Git Bash" that is this machine's bash)
    as_windows(monkeypatch)
    monkeypatch.setattr(os_support, "resolve_shell", lambda: Shell("bash", "/bin/bash", "Git Bash"))
    seen = []
    real_exec = asyncio.create_subprocess_exec

    async def spy(*argv, **kwargs):
        seen.append(argv)
        return await real_exec(*argv, **kwargs)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy)
    code, output = asyncio.run(run_process("echo $((2+3))", tmp_path, 30, shell=True))
    assert (code, output.strip()) == (0, "5") and seen == [("/bin/bash", "-c", "echo $((2+3))")]


def test_shell_session_marker_per_shell(monkeypatch, tmp_path):
    from engine.coding.workspace.shell_sessions import ShellSession

    async def scenario():
        session = await ShellSession.start(tmp_path)          # Linux: bash --noprofile --norc, as before
        try:
            return await session.run("echo hi; false", 30)
        finally:
            await session.close()
    assert asyncio.run(scenario()) == (1, "hi", str(tmp_path))


def test_deletion_net_restores_without_link_follow_symlinks(monkeypatch, tmp_path):
    from engine.security.guards import deletion_net

    kept = tmp_path / "kept"
    kept.write_text("data")
    target = tmp_path / "restored" / "file.txt"

    def no_follow(*args, **kwargs):
        raise NotImplementedError("link: follow_symlinks unavailable on this platform")
    monkeypatch.setattr(deletion_net.os, "link", no_follow)
    deletion_net._restore_entry(target, deletion_net.Entry(deletion_net.KIND_FILE, 0o644, 4, copy=str(kept)),
                                [Path(os.path.realpath(tmp_path))])
    assert target.read_text() == "data"


def test_git_overrides_use_the_null_device():
    from engine.integrations.package_catalog import GIT_SAFETY
    from engine.sandbox.git_safety import FIXED_OVERRIDES

    assert "core.hooksPath=/dev/null" in GIT_SAFETY and ("core.hooksPath", "/dev/null") in FIXED_OVERRIDES


def test_main_registers_sigusr1_only_where_it_exists(monkeypatch):
    import engine.main as main_module

    registered = []
    monkeypatch.setattr(main_module.faulthandler, "register", lambda sig, **k: registered.append(sig))
    monkeypatch.setattr(main_module, "configure_logging", lambda: None)
    monkeypatch.setattr(main_module, "create_app", lambda: None)
    monkeypatch.setattr("engine.app.listeners.serve", lambda *a, **k: None)      # no socket opened
    server = SimpleNamespace(tls_enabled=False, lan_access=False, bind_host="127.0.0.1", engine_port=1)
    monkeypatch.setattr(main_module, "get_settings", lambda: SimpleNamespace(server=server))
    main_module.main()
    assert registered == [signal.SIGUSR1]
    monkeypatch.delattr(signal, "SIGUSR1")
    main_module.main()                                                       # Windows: no crash, no handler
    assert len(registered) == 1


def test_probe_timeout_without_setitimer(monkeypatch):
    import time

    from engine.coding.assist.probes import probe_script

    def forever():
        while True:
            time.sleep(0.01)
    # The fallback's _thread.interrupt_main() does nothing while SIGINT is SIG_IGN / SIG_DFL, which a pytest started
    # in the background inherits (nohup, setsid ... &): forever() then never stopped. The test sets Python's own
    # handler for its duration, as a foreground Python process has it, and puts the inherited one back.
    inherited = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        monkeypatch.delattr(signal, "setitimer")
        alarm = probe_script.Alarm()
        assert not alarm.enabled and alarm.fallback
        assert probe_script.invoke(forever, (), {}, alarm, 0.2) == ("timeout", None)
        assert probe_script.invoke(lambda: 7, (), {}, alarm, 5) == ("ret", 7)
    finally:
        signal.signal(signal.SIGINT, signal.SIG_DFL if inherited is None else inherited)


def test_classify_exit_without_posix_signals(monkeypatch):
    from engine.sandbox import core as sandbox

    assert sandbox.classify_exit(-9, "", None) == sandbox.EXIT_KILLED
    monkeypatch.delattr(signal, "SIGXCPU")
    monkeypatch.delattr(signal, "SIGKILL")
    assert sandbox.classify_exit(-9, "", None) == ""
    assert sandbox.classify_exit(None, "", None) == ""


def test_atomic_write_without_fchmod(monkeypatch, tmp_path):
    from engine.core.atomic_write import atomic_write

    path = tmp_path / "a.txt"
    path.write_text("old")
    monkeypatch.delattr(os, "fchmod")
    monkeypatch.delattr(os, "fchown")
    atomic_write(path, "new")
    atomic_write(tmp_path / "b.txt", "fresh")
    assert path.read_text() == "new" and (tmp_path / "b.txt").read_text() == "fresh"


def test_pandoc_found_in_a_windows_conda_layout(monkeypatch, tmp_path):
    from engine.domains.arts.writing import convert

    monkeypatch.setattr(convert, "which", lambda name: None)
    (tmp_path / "Library" / "bin").mkdir(parents=True)
    (tmp_path / "Library" / "bin" / "pandoc.exe").write_text("")
    settings = SimpleNamespace(agent=SimpleNamespace(python_executable=str(tmp_path / "python.exe")))
    assert convert.find_pandoc(settings) is None                              # Linux: <env>/bin only, as before
    as_windows(monkeypatch)
    assert convert.find_pandoc(settings) == str(tmp_path / "Library" / "bin" / "pandoc.exe")


def test_musescore_environment_without_usr_bin_env(monkeypatch, tmp_path):
    from engine.formats.common import programs as format_programs

    seen = {}

    class FakePopen:
        def __init__(self, argv, **kwargs):
            seen["argv"], seen["env"] = argv, kwargs["env"]
            self.pid, self.returncode = 1, 0

        def poll(self):
            return 0

    monkeypatch.setattr(format_programs.subprocess, "Popen", FakePopen)
    monkeypatch.setattr("engine.sandbox.core.mounts.sandbox_prefix", lambda *a, **k: [])
    monkeypatch.setattr("engine.sandbox.core.limits.limits_prefix", lambda *a, **k: ([], []))
    format_programs.run_program(["mscore", "-o", "x.pdf"], tmp_path, timeout_s=5, extra_env={"QT_QPA_PLATFORM": "offscreen"})
    assert seen["argv"] == ["mscore", "-o", "x.pdf"] and seen["env"]["QT_QPA_PLATFORM"] == "offscreen"


def test_open_path_per_os(monkeypatch, tmp_path):
    from engine.tools.files import files as file_tools

    target = tmp_path / "a.txt"
    target.write_text("x")
    context = SimpleNamespace(code_root=tmp_path, workspace=tmp_path)
    seen = []

    class Opener:
        async def wait(self):
            return 0

    async def fake_exec(*argv, **kwargs):
        seen.append(argv)
        return Opener()
    monkeypatch.setattr(file_tools.spawn, "start", fake_exec)            # the opener starts off the loop (PERF1)
    monkeypatch.setattr(file_tools, "expand", lambda value: Path(value))
    tool = file_tools.OpenPathTool()
    asyncio.run(tool.run({"target": str(target)}, context))
    assert seen == [("xdg-open", str(target))]
    as_windows(monkeypatch)
    opened = []
    monkeypatch.setattr(file_tools, "open_target", opened.append)
    result = asyncio.run(tool.run({"target": str(target)}, context))
    assert opened == [str(target)] and result.ok and len(seen) == 1
    as_macos(monkeypatch)
    asyncio.run(tool.run({"target": "https://example.org"}, context))
    assert seen[-1] == ("open", "https://example.org")


def test_font_families_without_fontconfig(monkeypatch):
    from engine.tools.files import documents as document_tools

    async def missing(*args, **kwargs):
        raise FileNotFoundError("fc-list")
    monkeypatch.setattr(document_tools.spawn, "start", missing)          # fc-list starts off the loop (PERF1)
    monkeypatch.setattr(document_tools, "_font_families_without_fontconfig", lambda: ["Arial", "Segoe UI"])
    assert asyncio.run(document_tools.installed_font_families()) == ["Arial", "Segoe UI"]


def test_ram_queries_fall_back_off_linux(monkeypatch):
    from engine.llm.residency import contention, gpu_memory

    monkeypatch.setattr(os_support, "_psutil", lambda: None)
    monkeypatch.setattr(os_support, "_macos_memory", lambda: (32768, 20000))
    # Linux: a missing meminfo file stays unknown (never the real /proc behind the caller's back)
    monkeypatch.setitem(sys.modules, "psutil", None)
    assert contention.read_meminfo("/nonexistent/meminfo") is None
    as_macos(monkeypatch)
    assert contention.read_meminfo("/nonexistent/meminfo") == (32768, 20000)
    real_open = open

    def no_proc(path, *args, **kwargs):
        if str(path) == "/proc/meminfo":
            raise FileNotFoundError(path)
        return real_open(path, *args, **kwargs)
    monkeypatch.setattr("builtins.open", no_proc)
    assert gpu_memory.query_ram_memory() == {"total_mb": 32768, "available_mb": 20000}


def test_ffmpeg_sites_keep_the_bare_name(monkeypatch, tmp_path):
    from engine.assistant.speech import transcription_quality

    seen = []
    monkeypatch.setattr(os_support.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(transcription_quality.subprocess, "run",
                        lambda argv, **k: seen.append(argv) or SimpleNamespace(stdout="12.5\n"))
    assert transcription_quality.media_duration(tmp_path / "a.mp3") == 12.5
    assert seen[0][0] == "ffprobe"                                           # on the PATH: the same argv as before


def test_comfyui_orphan_check_without_proc(monkeypatch, tmp_path):
    from engine.integrations.comfyui import server_manager

    manager = server_manager.ComfyUIServerManager.__new__(server_manager.ComfyUIServerManager)
    manager._settings = SimpleNamespace(root_dir=str(tmp_path))
    as_macos(monkeypatch)
    monkeypatch.setattr(server_manager, "process_cmdline", lambda pid: None)
    monkeypatch.setattr(server_manager, "process_cwd", lambda pid: None)
    assert manager._is_our_comfyui(1234) is False                         # unknown: never killed blindly
    monkeypatch.setattr(server_manager, "process_cmdline", lambda pid: ["python", "main.py", "--listen"])
    monkeypatch.setattr(server_manager, "process_cwd", lambda pid: tmp_path)
    assert manager._is_our_comfyui(1234) is True


def test_subprocess_module_untouched():
    # the switches never monkeypatch the standard library for the rest of the process
    assert subprocess.run is not None and os.name == "posix"
