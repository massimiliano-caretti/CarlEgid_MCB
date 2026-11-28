"""
An exclusive, non-blocking OS lock on a file: one holder at a time, across processes AND inside one process.

  POSIX    fcntl.flock(LOCK_EX | LOCK_NB): the lock belongs to the open file description, so a second open of the same
           file (another process, or the same process again) cannot take it
  Windows  msvcrt.locking(LK_NBLCK) on the first byte: per handle, the same semantics

The OS releases the lock when the holder's file is closed or its process ends (a crash included): a stale lock file
on disk never blocks anyone. The lock file itself is left in place (deleting it while another process opens it would
race); it holds no data.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)


class FileLock:
    """A held lock; release() (or the end of the process) frees it."""

    def __init__(self, path: Path, descriptor: int):
        self.path, self._descriptor = path, descriptor

    @property
    def held(self) -> bool:
        return self._descriptor is not None

    def release(self) -> None:
        descriptor, self._descriptor = self._descriptor, None
        if descriptor is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass                                       # closing the handle frees it anyway
        finally:
            os.close(descriptor)


def try_lock(path: Path) -> FileLock | None:
    """The lock on `path` (created when missing), or None when another holder has it or the file cannot be opened."""
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        logger.warning("Lock file %s cannot be opened: %s", path, exc)
        return None
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(descriptor)
        return None
    return FileLock(path, descriptor)
