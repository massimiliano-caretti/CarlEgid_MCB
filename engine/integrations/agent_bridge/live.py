"""
Which chats are open right now, read without touching them:

  Claude Code   every running session writes ~/.claude/sessions/<pid>.json ({pid, sessionId, procStart, status,
                name, ...}); it is live when that process still runs AND started at procStart (a reused pid is not
                the session). status "busy" = answering, "idle" = waiting for its user.
  Codex         a thread open in a window holds an exclusive flock on ~/.codex/thread-writer-locks/<id>.lock; the
                held locks are listed in /proc/locks by device and inode. Nothing is locked or probed by CarlEgid.

Elsewhere than Linux /proc/locks does not exist: a Codex thread is then taken as open when its rollout file changed
in the last OPEN_GRACE_S seconds (a careful guess, never a write into a thread that may be open).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

OPEN_GRACE_S = 120


def _start_ticks(pid: int) -> str:
    """Field 22 of /proc/<pid>/stat (the process's start time in clock ticks), "" when it does not run."""
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return ""
    return raw[raw.rfind(")") + 2:].split()[19] if ")" in raw else ""


def _alive(pid: int, started: str) -> bool:
    if Path("/proc").is_dir():
        ticks = _start_ticks(pid)
        return bool(ticks) and (not started or ticks == str(started))
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def claude_sessions(claude_home: Path) -> dict[str, dict]:
    """{session id: {"pid", "status", "name", "entrypoint"}} of the Claude Code sessions running now."""
    found: dict[str, dict] = {}
    folder = claude_home / "sessions"
    try:
        names = [entry.name for entry in os.scandir(folder) if entry.name.endswith(".json")]
    except OSError:
        return found
    for name in names:
        try:
            record = json.loads((folder / name).read_text(encoding="utf-8"))
            pid = int(record["pid"])
            session = str(record["sessionId"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if _alive(pid, str(record.get("procStart") or "")):
            found[session] = {"pid": pid, "status": str(record.get("status") or ""), "name": str(record.get("name") or ""),
                              "entrypoint": str(record.get("entrypoint") or "")}
    return found


def held_flocks() -> set[tuple[int, int, int]] | None:
    """{(device major, minor, inode)} of the files with a lock held now; None where /proc/locks does not exist."""
    try:
        raw = Path("/proc/locks").read_text()
    except OSError:
        return None
    held = set()
    for line in raw.splitlines():
        fields = line.split()
        if len(fields) >= 6 and fields[1] in ("FLOCK", "POSIX", "OFDLCK"):
            try:
                major, minor, inode = fields[5].split(":")
                held.add((int(major, 16), int(minor, 16), int(inode)))
            except ValueError:
                continue
    return held


def codex_open(codex_home: Path, thread_id: str, rollout: Path | None, held: set | None) -> bool:
    """True when the Codex thread is open in a window (its writer lock held)."""
    if held is None:
        try:
            return rollout is not None and time.time() - rollout.stat().st_mtime < OPEN_GRACE_S
        except OSError:
            return False
    try:
        stat = (codex_home / "thread-writer-locks" / f"{thread_id}.lock").stat()
    except OSError:
        return False
    return (os.major(stat.st_dev), os.minor(stat.st_dev), stat.st_ino) in held
