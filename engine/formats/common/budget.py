"""
The hostile-file budget: the one set of limits every reader of an untrusted file (an attachment, a download, an
archive member) works within, instead of ad-hoc limits per reader.

  FileBudget               the limits: members of an archive, bytes per member and in total, compression ratio (a
                           small archive is never refused for its ratio), and where a reader needs them the size of
                           the file itself, the nesting depth and the time. ArchiveLimits (engine/tools/files/inspect)
                           is this class.
  check_listing()          refuses an archive whose DECLARED contents exceed the budget (count, sizes, ratio)
  FileBudget.check_written()  the same on what a program really wrote so far (bytes, entries)
  ByteBudget               counts the bytes really written (declared sizes can lie) and streams a member within the
                           budget (copy: a refused or failed copy leaves no partial file)
  zip_members() / zip_kind()  a zip's listing as ArchiveMembers (links and special files recognised)
  Deadline                 a time budget (expired() / check())
  check_size()             a file over its reader's limit is refused with the reader's own error and text
  read_capped()            at most `limit` bytes of a stream, the reader's error beyond it
  bounded_inflate()        zlib / gzip data decompressed within a limit (a bomb stops at limit + 1 bytes)
The errors: ArchiveError (the archive cannot be opened: another backend may still read it) and ArchiveUnsafe (refused
for safety: never retried another way); both are ValueError.
"""

from __future__ import annotations

import re
import stat
import time
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

MIB = 1024 * 1024
COPY_CHUNK = MIB


@dataclass(frozen=True)
class FileBudget:
    max_members: int = 5000
    max_member_bytes: int = 512 * MIB
    max_total_bytes: int = 1024 * MIB
    max_ratio: float = 200.0              # uncompressed / compressed size (bombs reach thousands)
    ratio_floor_bytes: int = 10 * MIB     # small archives are never refused for their ratio
    max_bytes: int | None = None          # the file itself (None: the reader's own rule)
    max_depth: int | None = None          # nesting (archives in archives, includes)
    max_seconds: float | None = None      # time

    def ratio_exceeded(self, total: int, archive_bytes: int) -> bool:
        return bool(archive_bytes) and total > self.ratio_floor_bytes and total / archive_bytes > self.max_ratio

    def check_written(self, total: int, count: int, archive_bytes: int) -> None:
        """What a program really wrote so far (bytes, entries) against the budget (ArchiveUnsafe beyond it)."""
        if count > self.max_members:
            raise ArchiveUnsafe(f"too many members (over {self.max_members})")
        if total > self.max_total_bytes:
            raise ArchiveUnsafe("contents too large")
        if self.ratio_exceeded(total, archive_bytes):
            raise ArchiveUnsafe("suspicious compression ratio (possible archive bomb)")

    def check_depth(self, depth: int, what: str = "nesting") -> None:
        if self.max_depth is not None and depth > self.max_depth:
            raise ArchiveUnsafe(f"{what} deeper than {self.max_depth} levels")


DEFAULT_BUDGET = FileBudget()


class ArchiveError(ValueError):
    """The archive cannot be opened (the text says why): another backend may still read it."""


class ArchiveUnsafe(ArchiveError):
    """The archive is refused for safety (zip-slip, limits, time): never retried with another backend."""


@dataclass
class ArchiveMember:
    name: str
    size: int = 0
    kind: str = "file"                    # file | dir | link | other
    compressed: int | None = None


def check_listing(members: list[ArchiveMember], archive_bytes: int, limits: FileBudget = DEFAULT_BUDGET) -> None:
    """Refuses archives whose declared contents exceed the limits (count, sizes, compression ratio)."""
    if len(members) > limits.max_members:
        raise ArchiveUnsafe(f"too many members ({len(members)} > {limits.max_members})")
    total = 0
    for member in members:
        if member.kind != "file":
            continue
        if member.size > limits.max_member_bytes:
            raise ArchiveUnsafe(f"member too large: {member.name} ({member.size:,} bytes)")
        if member.compressed and member.size > limits.ratio_floor_bytes and member.size / member.compressed > limits.max_ratio:
            raise ArchiveUnsafe(f"suspicious compression ratio (possible archive bomb): {member.name}")
        total += member.size
    if total > limits.max_total_bytes:
        raise ArchiveUnsafe(f"contents too large ({total:,} bytes)")
    if limits.ratio_exceeded(total, archive_bytes):
        raise ArchiveUnsafe("suspicious compression ratio (possible archive bomb)")


class ByteBudget:
    """Bytes really written (declared sizes can lie): stops the extraction beyond the limits."""

    def __init__(self, limits: FileBudget, archive_bytes: int):
        self.limits = limits
        self.archive_bytes = archive_bytes
        self.total = 0

    def add(self, size: int, name: str = "") -> None:
        self.total += size
        if self.total > self.limits.max_total_bytes:
            raise ArchiveUnsafe("contents too large")
        if self.limits.ratio_exceeded(self.total, self.archive_bytes):
            raise ArchiveUnsafe("suspicious compression ratio (possible archive bomb)")

    def copy(self, source, target: Path, name: str) -> None:
        """Streams source into target within the limits; a refused or failed copy leaves no partial file."""
        written = 0
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with target.open("wb") as handle:
                while chunk := source.read(COPY_CHUNK):
                    written += len(chunk)
                    if written > self.limits.max_member_bytes:
                        raise ArchiveUnsafe(f"member too large: {name}")
                    self.add(len(chunk), name)
                    handle.write(chunk)
        except BaseException:
            target.unlink(missing_ok=True)
            raise


def member_target(destination: Path, name: str) -> Path:
    """Where a member goes inside destination; ArchiveUnsafe for absolute paths, '..' and other escapes (zip-slip)."""
    clean = name.replace("\\", "/")
    if not clean or "\x00" in clean or clean.startswith("/") or re.match(r"^[A-Za-z]:", clean):
        raise ArchiveUnsafe(f"unsafe path in the archive: {name!r}")
    parts = [part for part in PurePosixPath(clean).parts if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise ArchiveUnsafe(f"unsafe path in the archive: {name!r}")
    root = destination.resolve()
    target = root.joinpath(*parts).resolve()
    if target != root and not target.is_relative_to(root):
        raise ArchiveUnsafe(f"unsafe path in the archive: {name!r}")
    return target


def zip_kind(info: zipfile.ZipInfo) -> str:
    """file | dir | link | other, from the mode a zip stores (0 when it stores only permissions, or none)."""
    kind = stat.S_IFMT(info.external_attr >> 16)
    if info.is_dir():
        return "dir"
    if kind == stat.S_IFLNK:
        return "link"
    if kind and kind != stat.S_IFREG:
        return "other"
    return "file"


def zip_members(infos: list[zipfile.ZipInfo], kind=zip_kind) -> list[ArchiveMember]:
    """A zip's listing as ArchiveMembers for check_listing (`kind` classifies each entry)."""
    return [ArchiveMember(info.filename, info.file_size, kind(info), info.compress_size or None) for info in infos]


class Deadline:
    """A time budget: expired() once `seconds` have passed since it was made; check() raises ArchiveUnsafe then."""

    def __init__(self, seconds: float, clock=None):
        self.seconds = seconds
        self._clock = clock or (lambda: time.monotonic())
        self.at = self._clock() + seconds

    def expired(self) -> bool:
        return self._clock() > self.at

    def check(self, what: str = "reading") -> None:
        if self.expired():
            raise ArchiveUnsafe(f"{what} timed out after {self.seconds:.0f} seconds")


def check_size(path: Path, max_bytes: int, error: type[Exception] = ArchiveUnsafe,
               message: str = "{name} is larger than {mb} MB") -> int:
    """
    The size of `path`, after refusing a file over max_bytes with error(message). The message takes {name} (the
    file name), {size} (its bytes), {limit} (max_bytes) and {mb} (max_bytes in whole MiB).
    """
    size = path.stat().st_size
    if size > max_bytes:
        raise error(message.format(name=path.name, size=size, limit=max_bytes, mb=max_bytes // MIB))
    return size


def read_capped(handle: BinaryIO | Any, limit: int, error: type[Exception] = ArchiveUnsafe,
                message: str | None = None) -> bytes:
    """
    At most `limit` bytes of the stream: one byte more is read to tell, and error(message) is raised then. The
    message is used as it is (it may hold a member's name), default "more than <limit> bytes".
    """
    data = handle.read(limit + 1)
    if len(data) > limit:
        raise error(f"more than {limit:,} bytes" if message is None else message)
    return data


def bounded_inflate(data: bytes, limit: int, error: type[Exception] = ArchiveUnsafe,
                    message: str = "the data expands beyond {limit:,} bytes", gzip: bool = False) -> bytes:
    """zlib (or gzip: gzip=True) data decompressed within `limit` bytes (a bomb stops at limit + 1)."""
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS if gzip else zlib.MAX_WBITS)
    out = decompressor.decompress(data, limit + 1)
    if len(out) > limit:
        raise error(message.format(limit=limit))
    return out
