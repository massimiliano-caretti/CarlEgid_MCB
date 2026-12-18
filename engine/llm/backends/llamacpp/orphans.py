"""
llama-server processes CarlEgid left behind, and the guard that keeps it from happening again.

Live 2026-12-17: a llama-server started on 12-15 by an engine that was later stopped kept 6.5 GB of the 8 GB GPU for
27 hours (start_new_session=True keeps it out of the engine's process group, so stopping the engine left it running).
The engines after it did not know it, found the GPU full and failed every turn of a local MoE model.

  with_parent_death(args)   the command run through util-linux `setpriv --pdeathsig TERM`: the kernel sends the
                            server SIGTERM when the engine dies, also on SIGKILL or a crash (no preexec_fn, which is
                            unsafe in a threaded process). Without setpriv (not Linux) the command as it was
  find(slot_dir)            the leftovers: processes named llama-server whose --slot-save-path is THIS data folder's
                            slot folder (so never another program's server, nor another CarlEgid install's) and
                            whose parent is gone (adopted by init or a systemd --user manager)
  reap(slot_dir)            SIGTERM to each, SIGKILL after a grace time; once per engine, before the first start
"""

from __future__ import annotations

import os
import shutil
import signal
import time
from pathlib import Path

from engine.llm.backends.llamacpp.common import logger

ADOPTERS = ("systemd", "init")             # who adopts an orphan: init, or the user's systemd (subreaper)
GRACE_S = 10.0


def with_parent_death(args: list[str]) -> list[str]:
    setpriv = shutil.which("setpriv") if os.name == "posix" and os.path.isdir("/proc") else None
    return [setpriv, "--pdeathsig", "TERM", "--", *args] if setpriv else list(args)


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError:
        return b""


def _parent(pid: int, proc: Path) -> int:
    stat = _read(proc / str(pid) / "stat").decode("utf-8", "replace")
    try:
        return int(stat[stat.rindex(")") + 2:].split()[1])
    except (ValueError, IndexError):
        return -1


def _name(pid: int, proc: Path) -> str:
    return _read(proc / str(pid) / "comm").decode("utf-8", "replace").strip()


def _slot_dir(argv: list[str]) -> str | None:
    for index, value in enumerate(argv[:-1]):
        if value == "--slot-save-path":
            return argv[index + 1]
    return None


def find(slot_dir: Path, proc: Path = Path("/proc")) -> list[int]:
    """PIDs of llama-server processes of this data folder whose engine is gone."""
    wanted = str(Path(slot_dir).resolve())
    found = []
    for entry in proc.iterdir() if proc.is_dir() else ():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if _name(pid, proc) != "llama-server":
            continue
        argv = [part.decode("utf-8", "replace") for part in _read(entry / "cmdline").split(b"\0") if part]
        slot = _slot_dir(argv)
        if slot is None or str(Path(slot).resolve()) != wanted:
            continue
        parent = _parent(pid, proc)
        if parent == 1 or _name(parent, proc) in ADOPTERS:
            found.append(pid)
    return found


def reap(slot_dir: Path) -> list[int]:
    """Stop the leftovers of this data folder; the PIDs stopped."""
    pids = find(slot_dir)
    for pid in pids:
        logger.warning("Stopping llama-server %d left running by an earlier engine (it held GPU memory)", pid)
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            continue
    deadline = time.monotonic() + GRACE_S
    while pids and time.monotonic() < deadline and any(_alive(pid) for pid in pids):
        time.sleep(0.2)
    for pid in pids:
        if _alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    return pids


def drop_kept_slots(slot_dir: Path, keeping: bool) -> int:
    """RT-7's kept slots (slot_keep.py: kept-* files only): with engines.slot_across_swaps on, those expired or beyond
    its limit; off, every one an earlier run kept (each holds a chat's prompt). The number removed."""
    if keeping:
        from engine.llm.backends.llamacpp.slot_keep import sweep
        return sweep(Path(slot_dir), time.time(), on=True)
    removed = 0
    for path in Path(slot_dir).glob("kept-*") if Path(slot_dir).is_dir() else ():
        try:
            path.unlink(missing_ok=True)
            removed += 1
        except OSError:
            continue
    return removed


def _alive(pid: int) -> bool:
    return Path(f"/proc/{pid}").exists() and _name(pid, Path("/proc")) == "llama-server"
