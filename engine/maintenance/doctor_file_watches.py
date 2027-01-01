"""
The doctor's "File watches" row (group "blockers", Settings > Health): Linux's per-user limit of watched files
(fs.inotify.max_user_watches) used up, usually by an editor open on large folders.

Seen on 2026-12-26 (an editor holding 42,800 of 65,536): `tail -f` ends with an error, a development server no longer
sees the files change, and systemd is not told that a finished command is over, so its unit stays listed as running
(about 200 of them after one test suite). Nothing else says why.

The check asks the kernel for ONE watch and gives it back at once: the answer is certain, where a count of the watches
in use would depend on the processes that can be read. Only when it is refused are the processes read, to name the
program that holds most. Nothing is changed: the hint is the command that raises the limit, for the owner to run.
"""

from __future__ import annotations

import ctypes
import errno
import os
import sys
from pathlib import Path

from engine.core.i18n import msg
from engine.maintenance.doctor import WARN, check

IN_DELETE_SELF = 0x400
LIMIT_FILE = Path("/proc/sys/fs/inotify/max_user_watches")
RAISED = 524288                              # about 1 KB of kernel memory each, taken only by the watches in use
HINT = (f"echo 'fs.inotify.max_user_watches={RAISED}' | sudo tee /etc/sysctl.d/60-inotify.conf "
        "&& sudo sysctl --system")


def exhausted() -> bool:
    """The kernel refuses one more watch to this user (False where it cannot be asked)."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        handle = libc.inotify_init1(os.O_CLOEXEC)
    except (OSError, AttributeError):
        return False
    if handle < 0:
        return False
    try:
        return libc.inotify_add_watch(handle, b"/proc/self", IN_DELETE_SELF) < 0 and ctypes.get_errno() == errno.ENOSPC
    finally:
        os.close(handle)                     # the watch goes with it


def holder(proc: Path = Path("/proc")) -> tuple[str, int]:
    """(program, watches) of the process of this user holding most watches; ("", 0) when none can be read."""
    best = ("", 0)
    for folder in proc.glob("[0-9]*"):
        count = 0
        try:
            for entry in (folder / "fdinfo").iterdir():
                try:
                    count += entry.read_text(errors="replace").count("inotify wd:")
                except OSError:
                    continue
            if count > best[1]:
                best = ((folder / "comm").read_text(errors="replace").strip(), count)
        except OSError:                      # another user's process, or one that ended meanwhile
            continue
    return best


def file_watches_check() -> dict | None:
    if not exhausted():
        return None
    try:
        limit = int(LIMIT_FILE.read_text())
    except (OSError, ValueError):
        limit = 0
    program, count = holder()
    return check("file_watches", "blockers", WARN, msg("File watches"),
                 msg("The {limit} files Linux lets your programs watch are all taken ({program} holds {count}): tail -f "
                     "and development servers may fail or miss the changes, and finished commands may stay listed as "
                     "running. This command raises the limit.", limit=limit, program=program or "?", count=count), HINT)


__all__ = ["HINT", "exhausted", "file_watches_check", "holder"]
