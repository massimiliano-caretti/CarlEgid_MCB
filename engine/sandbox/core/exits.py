"""Why a sandboxed run ended (timeout, out of memory, limits) in words."""

from __future__ import annotations

import re
import signal
import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    pass

from engine.sandbox.core.limits import ResourceLimits
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.sandbox.core.plan import SandboxPlan

EXIT_TIMEOUT, EXIT_OOM, EXIT_MEMORY, EXIT_CPU = "timeout", "out_of_memory", "memory_limit", "cpu_time_limit"
EXIT_KILLED, EXIT_FILES, EXIT_PROCESSES = "killed", "open_files_limit", "process_limit"
EXIT_FILE_SIZE = "file_size_limit"
EXIT_TEXT = {
    EXIT_FILE_SIZE: "failed: a file larger than the sandbox limit ({file_size}) was written",
    EXIT_TIMEOUT: "stopped: time limit of the command reached",
    EXIT_OOM: "killed: out of memory (sandbox memory limit {memory})",
    EXIT_MEMORY: "failed: memory limit of the sandbox reached ({memory})",
    EXIT_CPU: "killed: CPU time limit of the sandbox reached ({cpu})",
    EXIT_KILLED: "killed by a signal",
    EXIT_FILES: "failed: too many open files (sandbox limit {files})",
    EXIT_PROCESSES: "failed: too many processes (sandbox limit {processes})",
}


# ---------------------------------------------------------------------------
# Exit reasons
# ---------------------------------------------------------------------------

def _unit_result(unit: str | None) -> str:
    """Result of the systemd scope (e.g. oom-kill), then the failed unit is cleared."""
    if not unit:
        return ""
    try:
        shown = subprocess.run(["systemctl", "--user", "show", f"{unit}.scope", "-p", "Result", "--value"],
                               capture_output=True, text=True, timeout=5).stdout.strip()
        subprocess.run(["systemctl", "--user", "reset-failed", f"{unit}.scope"], capture_output=True, timeout=5)
        return shown
    except (OSError, subprocess.SubprocessError):
        return ""


def release_unit(unit: str | None) -> None:
    """
    Stops the run's transient scope once its result was read. systemd normally drops an empty scope by itself, but
    not always (seen after a kernel update: empty scopes stayed "active"), and a plan reused for a second command
    (LaTeX passes) then failed with "Unit ... was already loaded".
    """
    if not unit:
        return
    try:
        subprocess.run(["systemctl", "--user", "stop", f"{unit}.scope"], capture_output=True, timeout=5)
        subprocess.run(["systemctl", "--user", "reset-failed", f"{unit}.scope"], capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


def classify_exit(code: int | None, output: str, plan: SandboxPlan | None, unit_result: str = "") -> str:
    """Why a sandboxed run ended badly ("" = a normal exit, whatever its code)."""
    if code == -1 and output.startswith("Timed out"):
        return EXIT_TIMEOUT
    if unit_result == "oom-kill":
        return EXIT_OOM
    signal_number = None
    if code is not None and code < 0:
        signal_number = -code
    elif code is not None and 128 < code <= 128 + 64:
        signal_number = code - 128
    tail = output[-4000:]
    limits = plan.limits if plan else None
    if signal_number == getattr(signal, "SIGXCPU", -1) or "CPU time limit exceeded" in tail:     # POSIX only
        return EXIT_CPU
    if limits and limits.file_size_mb and (signal_number == getattr(signal, "SIGXFSZ", None)
                                           or re.search(r"File too large|EFBIG|File size limit exceeded", tail)):
        return EXIT_FILE_SIZE
    if limits and limits.memory_mb and re.search(r"MemoryError|Cannot allocate memory|std::bad_alloc|out of memory|"
                                                 r"JavaScript heap out of memory|OutOfMemoryError", tail):
        return EXIT_MEMORY
    if re.search(r"Too many open files|EMFILE", tail) and limits and limits.open_files:
        return EXIT_FILES
    if re.search(r"fork: (retry: )?Resource temporarily unavailable|can't start new thread|EAGAIN.*fork", tail) and limits:
        return EXIT_PROCESSES
    if signal_number == getattr(signal, "SIGKILL", -1):
        return EXIT_KILLED
    return ""


def exit_text(reason: str, plan: SandboxPlan | None) -> str:
    if not reason:
        return ""
    limits = plan.limits if plan and plan.limits else ResourceLimits()
    return EXIT_TEXT.get(reason, reason).format(memory=f"{limits.memory_mb} MB", cpu=f"{limits.cpu_s} s",
                                                files=limits.open_files, processes=limits.processes,
                                                file_size=f"{limits.file_size_mb} MB")
