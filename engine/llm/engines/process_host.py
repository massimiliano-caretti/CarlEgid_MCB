"""
The operating system side of the servers CarlEgid starts (lifecycle.py; tests replace it): spawn in a new process
group, start time, alive, signal a process group, the program found. Moved out of lifecycle.py (its size); re-exported
there.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path


class ProcessHost:
    """The operating system side (tests replace it): spawn, start time, alive, signal a process group."""

    def __init__(self):
        self._children: dict[int, subprocess.Popen] = {}

    def spawn(self, argv: list[str], cwd: str | None, log: Path, env: dict[str, str] | None = None) -> int:
        """env: variables added to CarlEgid's own for this process (RT-8's vLLM sleep mode; None = inherited)."""
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("ab") as handle:
            process = subprocess.Popen(argv, cwd=cwd or None, stdout=handle, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, start_new_session=True,
                                       env={**os.environ, **env} if env else None)
        self._children[process.pid] = process
        return process.pid

    def create_time(self, pid: int) -> float | None:
        import psutil

        try:
            return float(psutil.Process(pid).create_time())
        except (psutil.Error, OSError):
            return None

    def alive(self, pid: int) -> bool:
        child = self._children.get(pid)
        if child is not None and child.poll() is not None:     # reaped: never a zombie counted as running
            self._children.pop(pid, None)
            return False
        import psutil

        try:
            return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
        except (psutil.Error, OSError):
            return False

    def signal_group(self, pgid: int, number: int) -> None:
        try:
            os.killpg(pgid, number)
        except ProcessLookupError:
            pass

    def program_found(self, program: str, cwd: str | None) -> bool:
        if os.sep in program:
            path = Path(cwd or ".") / program if not os.path.isabs(program) else Path(program)
            return path.is_file() and os.access(path, os.X_OK)
        return shutil.which(program) is not None


__all__ = ["ProcessHost"]
