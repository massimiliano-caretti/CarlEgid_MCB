"""Resource limits of a sandboxed run (memory, CPU, files, processes) and their command prefix."""

from __future__ import annotations

import os
import shutil
import sys
import uuid
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    pass

from engine.sandbox.core.detection import systemd_scope_options, systemd_scope_works, total_memory_mb


# ---------------------------------------------------------------------------
# Resource limits
# ---------------------------------------------------------------------------

def default_file_size_mb() -> int:
    """Largest file a run may write when the setting is 0: a quarter of the free disk space, within 256 MB - 16 GB."""
    try:
        free_mb = shutil.disk_usage(os.path.expanduser("~")).free // (1024 * 1024)
    except OSError:
        return 2048
    return int(max(256, min(free_mb // 4, 16384)))


@dataclass
class ResourceLimits:
    cpu_s: int = 0              # CPU seconds per process (SIGXCPU, then SIGKILL 5 s later)
    memory_mb: int = 0          # memory of the whole run (cgroup) or data size per process (RLIMIT_DATA)
    open_files: int = 0
    processes: int = 0
    file_size_mb: int = 0       # largest file a run may write (RLIMIT_FSIZE: SIGXFSZ / "File too large")
    cpus: float = 0.0           # CPUs of the whole run (an environment's resources; cgroup CPUQuota or --cpus), 0 = all

    @classmethod
    def from_settings(cls, agent: Any = None, timeout_s: float = 600) -> "ResourceLimits":
        """Explicit settings, otherwise adaptive values (a safety net: the wall-clock timeout governs)."""
        cpus = os.cpu_count() or 2
        ram = total_memory_mb()
        cpu = int(getattr(agent, "sandbox_cpu_s", 0) or 0) or int(max(600, timeout_s * cpus))
        memory = int(getattr(agent, "sandbox_memory_mb", 0) or 0) or max(512, min(int(ram * 0.6), ram - 2048))
        files = int(getattr(agent, "sandbox_open_files", 0) or 0) or 4096
        processes = int(getattr(agent, "sandbox_processes", 0) or 0) or 1024
        file_size = int(getattr(agent, "sandbox_file_size_mb", 0) or 0) or default_file_size_mb()
        return cls(cpu, memory, files, processes, file_size)

    def describe(self) -> dict[str, Any]:
        return asdict(self)


def _user_process_count() -> int:
    """Tasks (threads) of this user: RLIMIT_NPROC counts every THREAD of the real user id, not its processes, so a
    limit of processes + the sandbox's allowance made the sandbox's own clone fail (EAGAIN) on any desktop whose
    programs run thousands of threads (found by the fresh-installation check, where no systemd user scope applies)."""
    uid, count = os.getuid(), 0
    try:
        for entry in os.scandir("/proc"):
            if entry.name.isdigit():
                try:
                    if entry.stat().st_uid == uid:
                        count += _threads(entry.path)
                except OSError:
                    continue
    except OSError:
        return 0
    return count


def _threads(process_dir: str) -> int:
    """num_threads of /proc/<pid>/stat (field 20; the command name before it may hold spaces), 1 when unreadable."""
    try:
        with open(f"{process_dir}/stat", "rb") as handle:
            fields = handle.read().rsplit(b")", 1)[1].split()
        return max(1, int(fields[17]))
    except (OSError, IndexError, ValueError):
        return 1


def new_unit_name() -> str:
    """A transient scope name unique for the session (a time-derived suffix repeated within minutes and collided)."""
    return f"carlegid-{os.getpid()}-{uuid.uuid4().hex[:16]}"


def limits_prefix(limits: ResourceLimits | None, unit: str | None = None) -> tuple[list[str], list[str]]:
    """(wrapper argv, mechanisms used) that applies the limits to the command that follows."""
    if limits is None or os.name != "posix":
        return [], []
    prefix: list[str] = []
    mechanisms: list[str] = []
    cgroup = sys.platform.startswith("linux") and systemd_scope_works()
    if cgroup:
        prefix += ["systemd-run", "--user", "--scope", "--quiet", *systemd_scope_options()]
        if unit:
            prefix += [f"--unit={unit}"]
        if limits.memory_mb:
            prefix += ["-p", f"MemoryMax={limits.memory_mb}M", "-p", "MemorySwapMax=0"]
        if limits.processes:
            prefix += ["-p", f"TasksMax={limits.processes}"]
        if limits.cpus:
            prefix += ["-p", f"CPUQuota={max(1, round(limits.cpus * 100))}%"]
        prefix += ["--"]
        mechanisms.append("systemd-scope")
    rlimits: list[tuple[str, str, int]] = []                      # (prlimit option, ulimit option, value)
    if limits.cpu_s:
        rlimits.append(("cpu", "t", limits.cpu_s))
    if limits.open_files:
        rlimits.append(("nofile", "n", limits.open_files))
    if not cgroup and limits.memory_mb:
        rlimits.append(("data", "d", limits.memory_mb * 1024))   # prlimit wants bytes, ulimit KiB (converted below)
    if not cgroup and limits.processes and sys.platform.startswith("linux"):
        rlimits.append(("nproc", "u", _user_process_count() + limits.processes))
    if limits.file_size_mb:
        rlimits.append(("fsize", "f", limits.file_size_mb * 1024))    # KiB blocks for ulimit; bytes for prlimit (below)
    if not rlimits:
        return prefix, mechanisms
    if shutil.which("prlimit"):
        options = []
        for name, _, value in rlimits:
            if name == "cpu":
                options.append(f"--cpu={value}:{value + 5}")      # soft: SIGXCPU (clear reason), hard: SIGKILL
            elif name in ("data", "fsize"):
                options.append(f"--{name}={value * 1024}")
            else:
                options.append(f"--{name}={value}")
        prefix += ["prlimit", *options, "--"]
        mechanisms.append("prlimit")
    else:
        settings = " ".join(f"-{flag} {value}" for _, flag, value in rlimits if flag != "t")
        cpu = next((value for name, _, value in rlimits if name == "cpu"), None)
        script = (f"ulimit -S -t {cpu}; ulimit -H -t {cpu + 5}; " if cpu else "") + (f"ulimit {settings}; " if settings else "")
        prefix += ["/bin/bash", "-c", script + 'exec "$@"', "carlegid-limits"]
        mechanisms.append("ulimit")
    return prefix, mechanisms
