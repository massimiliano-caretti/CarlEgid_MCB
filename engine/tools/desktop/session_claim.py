"""
The exclusive claim of a desktop by one desktop session (DESK-02; session.py re-exports every name here). Imported with
session.py only, on use, never at start-up.

  desktop_identity()   the desktop a session claims: one per X display or Wayland socket (else one per user session)
  DesktopClaim         an in-process lease AND a lock file (flock: released by the kernel when the process dies), so a
                       second request waits claim_wait_s or is refused (DesktopBusy), and two writers never interleave
"""

from __future__ import annotations

import asyncio
import os
import re
import threading
import time
from pathlib import Path


class SessionRefused(Exception):
    """A session cannot be opened or used by this requester now (the reason is in the message)."""


class DesktopBusy(SessionRefused):
    """Another session holds this desktop."""


def desktop_identity(env: dict | None = None) -> str:
    """The desktop a session claims: one per X display or Wayland socket (one per user session elsewhere)."""
    env = os.environ if env is None else env
    if env.get("WAYLAND_DISPLAY"):
        return f"wayland{env['WAYLAND_DISPLAY']}"
    if env.get("DISPLAY"):
        return f"x11{env['DISPLAY']}"
    return f"desktop-{os.getuid() if hasattr(os, 'getuid') else 'user'}"


_LEASES: dict[str, str] = {}              # desktop -> session id holding it in this process
_LEASES_LOCK = threading.Lock()


class DesktopClaim:
    def __init__(self, desktop: str, folder: Path, session_id: str):
        self.desktop, self.session_id = desktop, session_id
        safe = re.sub(r"[^\w.-]", "_", desktop)
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / f"{safe}.lock"
        self._handle = None

    def try_acquire(self) -> bool:
        with _LEASES_LOCK:
            if self.desktop in _LEASES:
                return False
            if not self._lock_file():
                return False
            _LEASES[self.desktop] = self.session_id
            return True

    def _lock_file(self) -> bool:
        try:
            import fcntl
        except ImportError:                               # Windows: the in-process lease only
            return True
        handle = open(self.path, "a+", encoding="utf-8")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()} {self.session_id}\n")
        handle.flush()
        self._handle = handle
        return True

    async def acquire(self, wait_s: float) -> None:
        deadline = time.monotonic() + max(0.0, wait_s)
        while not self.try_acquire():
            if time.monotonic() >= deadline:
                raise DesktopBusy(f"the desktop {self.desktop} is in use by another session: refused")
            await asyncio.sleep(0.05)

    def release(self) -> None:
        with _LEASES_LOCK:
            if _LEASES.get(self.desktop) == self.session_id:
                del _LEASES[self.desktop]
            if self._handle is not None:
                self._handle.close()                      # closing drops the flock
                self._handle = None
