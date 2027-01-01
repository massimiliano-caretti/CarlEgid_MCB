"""
The per-operating-system switches of CarlEgid: one code base for Linux, Windows and macOS, the right mechanism
chosen at run time.

Linux is the reference platform: on Linux every function here returns exactly what the code did before it existed
("/bin/bash -c", os.killpg, /proc, xdg-open, chmod 0o600), so its behaviour is byte-identical. Windows and macOS get
their own implementation of the same thing:

  shells          resolve_shell() / shell_argv(): bash on Linux; on macOS a newer Homebrew bash when installed, else
                  the system /bin/bash 3.2 (the commands CarlEgid writes stay bash-3.2 compatible); on Windows Git Bash,
                  then a working WSL bash, else PowerShell (pwsh, then Windows PowerShell). A PowerShell command line is
                  NOT parsed by the destructive-command guard (it only understands POSIX shells): shell_is_parsed()
                  tells the guard, which then asks for confirmation instead of running it unchecked.
  process trees   kill_tree(): killpg on POSIX (the processes start in their own session), `taskkill /T /F` on Windows.
  system facts    memory_mb(), process_cwd(), process_cmdline(): /proc on Linux; psutil when installed, else the
                  native calls (sysctl / vm_stat on macOS, GlobalMemoryStatusEx on Windows).
  desktop         open_command(): xdg-open on Linux, `open` on macOS; on Windows os.startfile (open_target()).
  secret files    protect_secret_file(): chmod 0o600 on POSIX; on Windows, where chmod only toggles read-only, the
                  file's ACL is reduced to the current user with icacls.
  devices         null_device(): os.devnull ("/dev/null" on POSIX, "nul" on Windows).

current_os() reads sys.platform at every call, so the tests switch platform with monkeypatch.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

LINUX, WINDOWS, MACOS = "linux", "windows", "macos"
POSIX_BASH = "/bin/bash"
# Newer bash from Homebrew (Apple Silicon, Intel): preferred on macOS over the system's bash 3.2
MACOS_BASHES = ("/opt/homebrew/bin/bash", "/usr/local/bin/bash")
# Git for Windows: the usual installation folders (machine-wide, 32-bit, per user)
GIT_BASH_DIRS = ("%ProgramFiles%\\Git\\bin", "%ProgramFiles(x86)%\\Git\\bin", "%LOCALAPPDATA%\\Programs\\Git\\bin",
                 "%ProgramW6432%\\Git\\bin")
WSL_PROBE_TIMEOUT_S = 10
KILL_TIMEOUT_S = 15
WSL_LABEL = "WSL bash"

_cache: dict[str, object] = {}


def current_os() -> str:
    """'windows', 'macos' or 'linux' (every other POSIX system behaves like Linux)."""
    if sys.platform.startswith(("win", "cygwin", "msys")):
        return WINDOWS
    if sys.platform == "darwin":
        return MACOS
    return LINUX


def is_windows() -> bool:
    return current_os() == WINDOWS


def is_macos() -> bool:
    return current_os() == MACOS


def clear_cache() -> None:
    _cache.clear()


# ---------------------------------------------------------------------------
# Shells
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Shell:
    kind: str           # "bash" or "powershell"
    program: str        # the executable
    label: str = ""     # for the doctor and the logs: "bash", "Git Bash", "WSL bash", "PowerShell"

    @property
    def posix(self) -> bool:
        return self.kind == "bash"


def windows_path(spec: str) -> Path | None:
    """'%VARIABLE%\\folder\\file' -> Path(environment value, folder, file); None when the variable is not set."""
    match = re.match(r"%([^%]+)%\\?(.*)$", spec)
    if not match:
        return Path(*spec.split("\\")) if spec else None
    base = os.environ.get(match.group(1))
    if not base:
        return None
    return Path(base, *[part for part in match.group(2).split("\\") if part])


def _windows_git_bash() -> str | None:
    for folder in GIT_BASH_DIRS:
        base = windows_path(folder)
        candidate = base / "bash.exe" if base is not None else None
        if candidate is not None and candidate.is_file():
            return str(candidate)
    found = shutil.which("bash")
    if found and "system32" not in found.lower() and "windowsapps" not in found.lower():
        return found                        # a bash on the PATH that is not the WSL launcher (MSYS2, Cygwin, Git)
    return None


def _windows_wsl_bash() -> str | None:
    """The WSL launcher, only when a distribution answers (System32\\bash.exe exists even with none installed)."""
    root = os.environ.get("SystemRoot") or os.environ.get("windir") or "C:\\Windows"
    candidate = Path(root) / "System32" / "bash.exe"
    if not candidate.is_file():
        return None
    try:
        done = subprocess.run([str(candidate), "-c", "echo ok"], capture_output=True, text=True,
                              timeout=WSL_PROBE_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return None
    return str(candidate) if done.returncode == 0 and "ok" in done.stdout else None


def _detect_shell() -> Shell:
    system = current_os()
    if system == WINDOWS:
        git_bash = _windows_git_bash()
        if git_bash:
            return Shell("bash", git_bash, "Git Bash")
        wsl = _windows_wsl_bash()
        if wsl:
            return Shell("bash", wsl, WSL_LABEL)
        power = shutil.which("pwsh") or shutil.which("powershell")
        return Shell("powershell", power or "powershell.exe", "PowerShell")
    if system == MACOS:
        newer = next((path for path in MACOS_BASHES if os.access(path, os.X_OK)), None)
        return Shell("bash", newer or POSIX_BASH, "bash")
    return Shell("bash", POSIX_BASH, "bash")


def resolve_shell() -> Shell:
    """The shell CarlEgid runs command lines with on this machine (detected once per process)."""
    key = f"shell:{current_os()}"
    shell = _cache.get(key)
    if shell is None:
        shell = _detect_shell()
        _cache[key] = shell
        if current_os() != LINUX:
            logger.info("Command shell: %s (%s)", shell.label, shell.program)
    return shell                                                   # type: ignore[return-value]


def shell_argv(command: str, shell: Shell | None = None) -> list[str]:
    """argv that runs one command line: [bash, "-c", line] (Linux: exactly ["/bin/bash", "-c", line])."""
    shell = shell or resolve_shell()
    if shell.posix:
        return [shell.program, "-c", command]
    return [shell.program, "-NoProfile", "-NonInteractive", "-Command", command]


def interactive_shell_argv(shell: Shell | None = None) -> list[str]:
    """argv of a long-lived shell reading commands from stdin (no user profile)."""
    shell = shell or resolve_shell()
    if shell.posix:
        return [shell.program if current_os() != LINUX else "bash", "--noprofile", "--norc"]
    return [shell.program, "-NoProfile", "-NonInteractive", "-Command", "-"]


def sandboxed_shell_argv(prefix: list[str], command: str) -> list[str]:
    """
    argv of a command line under a sandbox prefix: with a prefix the line runs inside it (bubblewrap on Linux, the
    ulimit wrapper on macOS, a Linux container on every OS), where /bin/bash is the shell; without one the line runs
    on this machine with resolve_shell(). Linux: always [*prefix, "/bin/bash", "-c", command].
    """
    if prefix:
        return [*prefix, POSIX_BASH, "-c", command]
    return shell_argv(command)


def bash_argv(script: str) -> list[str]:
    """argv for a script CarlEgid itself writes in bash syntax: the resolved bash, else "bash" (fails if missing)."""
    shell = resolve_shell()
    return [shell.program if shell.posix else "bash", "-c", script]


def shell_is_parsed(shell: Shell | None = None) -> bool:
    """
    True when the destructive-command guard can read this shell's command lines: POSIX shells whose paths are this
    machine's. WSL bash is not (its paths are the Linux side's, /mnt/c/...: like ssh / chroot, always asked).
    """
    shell = shell or resolve_shell()
    return shell.posix and shell.label != WSL_LABEL


# ---------------------------------------------------------------------------
# Process trees
# ---------------------------------------------------------------------------

def kill_tree(pid: int, *, force: bool = True) -> None:
    """
    Ends a process and its children. POSIX: the process group (the processes are started with
    start_new_session=True), SIGKILL or SIGTERM, raising ProcessLookupError / PermissionError like os.killpg.
    Windows: taskkill /T /F (the tree; always forced: console programs have no window to close gracefully, a
    non-forced taskkill would fail on them); ProcessLookupError when the process is gone.
    """
    if current_os() != WINDOWS:
        os.killpg(pid, signal.SIGKILL if force else signal.SIGTERM)
        return
    command = ["taskkill", "/PID", str(int(pid)), "/T", "/F"]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=KILL_TIMEOUT_S,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        raise PermissionError(f"taskkill failed: {exc}") from exc
    if done.returncode == 128:                                      # "process not found"
        raise ProcessLookupError(pid)
    if done.returncode != 0:
        raise PermissionError((done.stderr or done.stdout or "taskkill failed").strip())


def pid_alive(pid: int) -> bool:
    """
    Whether a process with this PID exists. POSIX: kill(pid, 0). Windows: OpenProcess + GetExitCodeProcess (there
    os.kill(pid, 0) would TERMINATE the process, never use it as a probe).
    """
    if pid <= 0:
        return False
    if current_os() != WINDOWS:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True                                             # exists, owned by another user
        return True
    import ctypes

    kernel32 = ctypes.windll.kernel32                               # type: ignore[attr-defined]
    handle = kernel32.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == 259                                    # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def detached_options() -> dict:
    """Popen options for a background service that outlives the launcher (no console window on Windows)."""
    if current_os() == WINDOWS:
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
                | getattr(subprocess, "DETACHED_PROCESS", 0x8)}
    return {"start_new_session": True}


def new_session_options() -> dict:
    """Popen options that put the child in its own process group (what kill_tree ends as a whole)."""
    if current_os() == WINDOWS:
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {"start_new_session": True}


# ---------------------------------------------------------------------------
# System facts
# ---------------------------------------------------------------------------

def _psutil():
    try:
        import psutil
    except ImportError:
        return None
    return psutil


def _linux_meminfo() -> tuple[int, int] | None:
    values: dict[str, int] = {}
    try:
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                name, _, rest = line.partition(":")
                values[name] = int(rest.split()[0]) // 1024
    except (OSError, ValueError, IndexError):
        return None
    if "MemTotal" not in values:
        return None
    return values["MemTotal"], values.get("MemAvailable", values.get("MemFree", 0))


def _windows_memory() -> tuple[int, int] | None:
    import ctypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):    # type: ignore[attr-defined]
        return None
    return status.ullTotalPhys // 2**20, status.ullAvailPhys // 2**20


def parse_vm_stat(text: str) -> int | None:
    """Available bytes from macOS `vm_stat`: free + inactive + speculative + purgeable pages."""
    import re

    size = re.search(r"page size of (\d+) bytes", text)
    page = int(size.group(1)) if size else 4096
    pages = 0
    found = False
    for name in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"):
        match = re.search(rf"^{name}:\s+(\d+)", text, re.MULTILINE)
        if match:
            pages += int(match.group(1))
            found = True
    return pages * page if found else None


def _macos_memory() -> tuple[int, int] | None:
    try:
        total = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True,
                                   timeout=5).stdout.strip())
        available = parse_vm_stat(subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return total // 2**20, (available if available is not None else 0) // 2**20


def memory_mb() -> tuple[int, int] | None:
    """(total MB, available MB) of the RAM: /proc/meminfo on Linux, psutil when installed, else the OS call."""
    system = current_os()
    if system == LINUX:
        found = _linux_meminfo()
        if found:
            return found
    psutil = _psutil()
    if psutil is not None:
        try:
            info = psutil.virtual_memory()
            return info.total // 2**20, info.available // 2**20
        except Exception:
            pass
    try:
        if system == WINDOWS:
            return _windows_memory()
        if system == MACOS:
            return _macos_memory()
    except Exception as exc:                                       # a missing API: unknown, never a crash
        logger.debug("Memory not read: %s", exc)
    return None


def process_cwd(pid: int) -> Path | None:
    """The working folder of a running process (None when it cannot be read)."""
    if current_os() == LINUX:
        try:
            return Path(os.readlink(f"/proc/{pid}/cwd"))
        except OSError:
            return None
    psutil = _psutil()
    if psutil is None:
        return None
    try:
        return Path(psutil.Process(pid).cwd())
    except Exception:
        return None


def process_cmdline(pid: int) -> list[str] | None:
    """The argv of a running process (None when it cannot be read)."""
    if current_os() == LINUX:
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as handle:
                raw = handle.read()
        except OSError:
            return None
        return [part.decode(errors="replace") for part in raw.split(b"\0") if part]
    psutil = _psutil()
    if psutil is None:
        return None
    try:
        return list(psutil.Process(pid).cmdline())
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Desktop, files, devices
# ---------------------------------------------------------------------------

def open_command(target: str) -> list[str] | None:
    """argv that opens a file / folder / URL with the default application; None on Windows (os.startfile)."""
    system = current_os()
    if system == WINDOWS:
        return None
    return ["open" if system == MACOS else "xdg-open", target]


def open_target(target: str) -> None:
    """Windows only: opens with the associated application (os.startfile)."""
    os.startfile(target)                                           # type: ignore[attr-defined]


def protect_secret_file(path: str | os.PathLike) -> None:
    """Only the current user may read the file: chmod 0o600 on POSIX, an owner-only ACL on Windows (icacls)."""
    if current_os() != WINDOWS:
        os.chmod(path, 0o600)
        return
    user = os.environ.get("USERNAME") or ""
    if not user:
        return
    domain = os.environ.get("USERDOMAIN") or ""
    account = f"{domain}\\{user}" if domain else user
    try:
        subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{account}:F"], capture_output=True,
                       timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Secret file %s not restricted to the current user: %s", path, exc)


def write_private_text(path: str | os.PathLike, text: str) -> None:
    """
    Writes a NEW file readable only by the current user from its creation (POSIX: created with mode 0o600, never
    world-readable even for an instant; Windows: the owner-only ACL right after). FileExistsError if it exists.
    """
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(text.encode("utf-8"))
    try:
        protect_secret_file(path)
    except OSError as exc:
        logger.warning("Private file %s not restricted further: %s", path, exc)


def null_device() -> str:
    return os.devnull


def program(name: str) -> str:
    """
    argv[0] for an optional program: the bare name when it is on the PATH (so the command line is unchanged), else
    the copy found by engine/core/program_paths.which in the extra folders (conda environment, ~/.local/opt,
    tools.extra_program_dirs), else the bare name (the call then fails as before with "not found").
    """
    if shutil.which(name):
        return name
    from engine.core.platform.program_paths import which

    return which(name) or name


# Older NVIDIA drivers on Windows put nvidia-smi here instead of System32 (which is on the PATH)
NVSMI_WINDOWS = "%ProgramFiles%\\NVIDIA Corporation\\NVSMI\\nvidia-smi.exe"


def nvidia_smi() -> str:
    """argv[0] for nvidia-smi: program("nvidia-smi"), plus the NVSMI folder of the older Windows drivers."""
    found = program("nvidia-smi")
    if found == "nvidia-smi" and current_os() == WINDOWS and not shutil.which(found):
        candidate = windows_path(NVSMI_WINDOWS)
        if candidate is not None and candidate.is_file():
            return str(candidate)
    return found


def find_program(name: str) -> str | None:
    """Whether an optional program is installed: the PATH, then the extra folders of program_paths.which."""
    from engine.core.platform.program_paths import which

    return shutil.which(name) or which(name)


def parse_ps_parents(text: str) -> dict[int, list[int]]:
    """`ps -A -o pid= -o ppid=` output -> {parent pid: [child pids]}."""
    children: dict[int, list[int]] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            children.setdefault(int(parts[1]), []).append(int(parts[0]))
    return children


def process_tree(root: int) -> set[int]:
    """
    A process and all its descendants where /proc is missing (macOS, Windows): psutil when installed, else `ps` on
    macOS; {root} alone when neither is available (callers then treat the other processes as foreign: safe side).
    """
    psutil = _psutil()
    if psutil is not None:
        try:
            return {root} | {child.pid for child in psutil.Process(root).children(recursive=True)}
        except Exception:
            return {root}
    if current_os() != MACOS:
        return {root}
    try:
        text = subprocess.run(["ps", "-A", "-o", "pid=", "-o", "ppid="], capture_output=True, text=True,
                              timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return {root}
    children = parse_ps_parents(text)
    result, stack = set(), [root]
    while stack:
        pid = stack.pop()
        if pid not in result:
            result.add(pid)
            stack.extend(children.get(pid, []))
    return result
