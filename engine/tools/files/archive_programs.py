"""
The extraction programs (7z, bsdtar, unrar, zstd...) run with a fixed locale, watched while they write into a staging
folder (killed beyond the hostile-file budget or the time), and the decompressors of single streams. Part of the
safe extractor of engine/tools/files/inspect.py (which re-exports every name).
"""

from __future__ import annotations

import bz2
import gzip
import lzma
import os
import stat
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from engine.core.platform import processes
from engine.core.platform.os_support import kill_tree
from engine.core.platform.program_paths import which
from engine.formats.common.budget import ArchiveError, ArchiveUnsafe, Deadline
from engine.tools.files.archive_formats import ArchiveLimits

SEVEN_ZIP_TIMEOUT_S = 300            # default time limit of an extraction program
LISTING_TIMEOUT_S = 120
WATCH_INTERVAL_S = 0.25
# Programs run with a fixed locale: listings with English month names and stable messages
PROGRAM_ENV = {**os.environ, "LC_ALL": "C", "LANG": "C"}


# --------------------------------------------------------------------------- #
# Running programs (killed beyond the limits or the time)
# --------------------------------------------------------------------------- #

def _kill(process: subprocess.Popen) -> None:
    try:
        kill_tree(process.pid)                      # the process group on POSIX, taskkill /T /F on Windows
    except OSError:
        process.kill()
    process.wait()


def _program(*names: str) -> str | None:
    for name in names:
        found = which(name)
        if found:
            return found
    return None


def _run_listing(command: list[str]) -> str:
    try:
        result = processes.run(command, capture_output=True, text=True, errors="replace", timeout=LISTING_TIMEOUT_S,
                                stdin=subprocess.DEVNULL, env=PROGRAM_ENV)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ArchiveError(f"{Path(command[0]).name} cannot read the archive: {exc}") from exc
    if result.returncode != 0:
        raise ArchiveError(f"{Path(command[0]).name} cannot read the archive: "
                           f"{result.stderr.strip()[-300:] or result.stdout.strip()[-300:]}")
    return result.stdout


def _staging_usage(folder: Path) -> tuple[int, int]:
    """(bytes, entries) written so far under folder (links not followed)."""
    total = count = 0
    for directory, folders, files in os.walk(folder, followlinks=False):
        for name in files + folders:
            count += 1
            try:
                info = os.lstat(os.path.join(directory, name))
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
    return total, count


def _run_watched(command: list[str], staging: Path, archive_bytes: int, limits: ArchiveLimits, timeout_s: float) -> None:
    """Runs an extraction program into staging, killing it when the output exceeds the limits or the time is up."""
    with tempfile.TemporaryFile() as errors:
        try:
            process = subprocess.Popen(command, cwd=staging, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=errors, start_new_session=True, env=PROGRAM_ENV)
        except OSError as exc:
            raise ArchiveError(f"the program {command[0]} is not installed") from exc
        deadline = Deadline(timeout_s)
        try:
            with processes.tracked(process):        # a stopped task kills it (engine/core/platform/processes.py)
                while process.poll() is None:
                    limits.check_written(*_staging_usage(staging), archive_bytes)
                    deadline.check("extraction")
                    time.sleep(WATCH_INTERVAL_S)
            processes.check_cancelled()
        except BaseException:
            _kill(process)
            raise
        limits.check_written(*_staging_usage(staging), archive_bytes)
        if process.returncode != 0:
            errors.seek(0)
            raise ArchiveError(f"{Path(command[0]).name} failed: {errors.read().decode(errors='replace').strip()[-600:]}")


class _ProgramStream:
    """The decompressed output of a program (zstd -dc, lz4 -dc, uncompress -c...), killed after timeout_s."""

    def __init__(self, command: list[str], timeout_s: float):
        self._errors = tempfile.TemporaryFile()
        try:
            self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=self._errors,
                                            start_new_session=True, env=PROGRAM_ENV)
        except OSError as exc:
            self._errors.close()
            raise ArchiveError(f"the program {command[0]} is not installed") from exc
        self._scope = processes.current_scope()     # a stopped task kills it (engine/core/platform/processes.py)
        if self._scope is not None:
            try:
                self._scope.register(self.process)
            except processes.ProcessCancelled:
                self.process.wait()
                self._errors.close()
                raise
        self._name = Path(command[0]).name
        self.timed_out = False
        self._timeout_s = timeout_s
        self._timer = threading.Timer(timeout_s, self._expire)
        self._timer.start()

    def _expire(self) -> None:
        self.timed_out = True
        _kill(self.process)

    def read(self, size: int = -1) -> bytes:
        return self.process.stdout.read(size)

    def close(self, check: bool = True) -> None:
        self._timer.cancel()
        if self.process.poll() is None and not check:
            _kill(self.process)
        try:
            self.process.stdout.close()
        except OSError:
            pass
        code = self.process.wait()
        if self._scope is not None:
            self._scope.unregister(self.process)
        self._errors.seek(0)
        message = self._errors.read().decode(errors="replace").strip()[-600:]
        self._errors.close()
        if check and code != 0:
            raise ArchiveError(f"{self._name} failed: {message or f'exit code {code}'}")


# --------------------------------------------------------------------------- #
# Decompressors of single streams (tar.* and single compressed files)
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class _Decompressor:
    name: str                                  # "python", "zstandard module", "zstd"...
    available: Callable[[], bool]
    open: Callable[[Path, float], object]      # (path, timeout) -> readable binary stream with close()


def _module(name: str) -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _open_zstd_module(path: Path, timeout_s: float):
    import zstandard

    handle = path.open("rb")
    reader = zstandard.ZstdDecompressor().stream_reader(handle, read_across_frames=True, closefd=True)
    return reader


def _open_lz4_module(path: Path, timeout_s: float):
    import lz4.frame

    return lz4.frame.open(path, "rb")


def _program_decompressor(name: str, arguments: list[str]) -> _Decompressor:
    return _Decompressor(name, lambda: bool(which(name)),
                         lambda path, timeout: _ProgramStream([which(name) or name, *arguments, "--", str(path)], timeout))


DECOMPRESSORS: dict[str, list[_Decompressor]] = {
    "gz": [_Decompressor("python gzip", lambda: True, lambda path, timeout: gzip.open(path, "rb"))],
    "bz2": [_Decompressor("python bz2", lambda: True, lambda path, timeout: bz2.open(path, "rb"))],
    "xz": [_Decompressor("python lzma", lambda: True, lambda path, timeout: lzma.open(path, "rb"))],
    "lzma": [_Decompressor("python lzma", lambda: True, lambda path, timeout: lzma.open(path, "rb", format=lzma.FORMAT_ALONE))],
    "zst": [_Decompressor("zstandard module", lambda: _module("zstandard"), _open_zstd_module),
            _program_decompressor("zstd", ["-dc"])],
    "lz4": [_Decompressor("lz4 module", lambda: _module("lz4"), _open_lz4_module),
            _program_decompressor("lz4", ["-dc"])],
    # uncompress is gzip's script on most systems; gzip -d reads .Z itself
    "Z": [_program_decompressor("uncompress", ["-c"]), _program_decompressor("gzip", ["-dc"])],
    "lz": [_program_decompressor("lzip", ["-dc"])],
}


def _close_stream(stream, check: bool) -> None:
    """Closes a decompressed stream; a program stopped by its time limit is a final refusal (ArchiveUnsafe)."""
    if isinstance(stream, _ProgramStream):
        try:
            stream.close(check=check)
        finally:
            if stream.timed_out:
                raise ArchiveUnsafe(f"decompression timed out after {stream._timeout_s:.0f} seconds")
    else:
        stream.close()
