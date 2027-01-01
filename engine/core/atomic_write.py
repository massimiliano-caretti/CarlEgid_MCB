"""
Atomic replacement of source files.

  atomic_write(path, data)   writes a temporary file in the same folder, fsyncs it and
                             renames it over the target with os.replace: other programs
                             (editors, test runners, file watchers) see either the old
                             file or the new one, never a half-written file.

Details (as in antirez's ds4 agent_replace_file):
  - symbolic links are followed: the real target is replaced, the link stays a link
  - hard-linked files (st_nlink > 1) are refused: a rename would split them, and the
    other names would silently keep the old content. The names CarlEgid itself holds for a while (the
    deletion snapshot of a run in progress, OWN_NAMES) do not count: they are there to keep the old content
  - mode and owner of the existing file are kept (owner when permitted), and on Linux
    its extended attributes (ACLs included) are copied when they can be read
  - a new file gets the usual permissions (0666 minus the umask)
  - if the folder is not writable but the file is, the file is written in place
    (today's behaviour) rather than failing

  read_text_file / decode_text / encode_text   the text of an existing file for editing, with its format
                             (encoding: UTF-8, UTF-8 with BOM, UTF-16 with BOM, or a legacy 8-bit one;
                             dominant line ending):
                             the tools edit the text with "\n" and write it back in the original format, so a
                             CRLF or latin-1 file is not silently converted
"""

from __future__ import annotations

import logging
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

TEMP_SUFFIX = ".carlegid-tmp"
# A temporary file of the same target older than this is a crash's leftover (a write lasts seconds; L6.1: a SIGKILL
# between fsync and rename leaves one): removed by the next write of that file, never by a scan of the user's folders
STALE_TEMP_S = 600
# (real path, its stat) -> how many of the file's names are CarlEgid's own; filled by who makes them
# (engine/security/guards/snapshot_names.py), which is also told what CarlEgid wrote or removed on purpose
OWN_NAMES: list[Callable[[str, os.stat_result], int]] = []
WROTE: list[Callable[[str, bool], None]] = []                # (real path, is it empty now)
REMOVED: list[Callable[[str], None]] = []                    # (path)


UTF8_BOM = b"\xef\xbb\xbf"
# Tried in order when a file is not UTF-8; latin-1 decodes any byte, so decoding never fails
LEGACY_ENCODINGS = ("cp1252", "latin-1")


UTF16 = "utf-16"
UTF16_BOMS = {b"\xff\xfe": "le", b"\xfe\xff": "be"}     # Notepad "Unicode", PowerShell 5 output (little-endian)


@dataclass(frozen=True)
class TextFormat:
    """
    How a text file is stored: the tools work on "\n" text and write it back in this format. `encoding` always
    decodes the file's bytes as they are (utf-8-sig and utf-16 strip their byte order mark); `byte_order` ("le" /
    "be") is set for UTF-16 only, so the file is written back with the same byte order mark and order.
    """
    encoding: str = "utf-8"
    newline: str = "\n"
    byte_order: str = ""


def _utf16_byte_order(data: bytes) -> str:
    """ "le" / "be" for a UTF-16 file with its byte order mark ("" otherwise; a UTF-32 LE mark is not UTF-16)."""
    if data[:4] == b"\xff\xfe\x00\x00":
        return ""
    return UTF16_BOMS.get(data[:2], "")


def decode_text(data: bytes) -> tuple[str, TextFormat]:
    """
    Text of the file with "\n" line endings and its format. The dominant line ending is kept (a mostly-CRLF file is
    written back as CRLF); the encoding is UTF-16 with its byte order mark, UTF-8 (with or without BOM) or, failing
    that, a legacy 8-bit one.
    """
    byte_order = _utf16_byte_order(data)
    text = None
    if byte_order:
        try:
            text, encoding = data.decode(UTF16), UTF16
        except UnicodeDecodeError:                   # an odd length or lone surrogates: not really UTF-16
            byte_order = ""
    if text is None:
        for encoding in ("utf-8-sig" if data.startswith(UTF8_BOM) else "utf-8", *LEGACY_ENCODINGS):
            try:
                text = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
    crlf = text.count("\r\n")
    newline = "\r\n" if crlf > text.count("\n") - crlf else "\n"
    return text.replace("\r\n", "\n"), TextFormat(encoding, newline, byte_order)


def encode_text(text: str, fmt: TextFormat | None = None) -> bytes:
    """Bytes of `text` in the file format (raises UnicodeEncodeError when a character does not fit the encoding)."""
    fmt = fmt or TextFormat()
    if fmt.encoding in ("utf-8-sig", UTF16):
        text = text.removeprefix("\ufeff")                     # the format writes the mark: never two
    if fmt.newline == "\r\n":
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    if fmt.encoding == UTF16:
        order = fmt.byte_order or "le"
        bom = next(mark for mark, name in UTF16_BOMS.items() if name == order)
        return bom + text.encode(f"utf-16-{order}")
    return text.encode(fmt.encoding)


def read_text_file(path: Path | str) -> tuple[str, TextFormat, bytes]:
    """(text with "\n" endings, format, original bytes) of an existing file. Raises OSError."""
    data = Path(path).read_bytes()
    text, fmt = decode_text(data)
    return text, fmt, data


def encoding_problem(text: str, fmt: TextFormat, path: Path | str) -> str | None:
    """Why `text` cannot be written in the file's encoding (None = it can)."""
    try:
        encode_text(text, fmt)
    except UnicodeEncodeError as exc:
        return (f"{Path(path).name} is encoded as {fmt.encoding} and the new text contains {exc.object[exc.start:exc.end]!r}, "
                "which that encoding cannot store: use a character it supports (or convert the file to UTF-8 explicitly)")
    return None


class AtomicWriteError(OSError):
    """The file cannot be replaced safely (hard link, not a regular file, changed while writing)."""


def _umask() -> int:
    """Current umask without changing it (os.umask would race with other threads)."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("Umask:"):
                return int(line.split()[1], 8)
    except (OSError, ValueError, IndexError):
        pass
    return 0o022


def replace_problem(path: Path) -> str | None:
    """Why the file cannot be replaced atomically (None = it can, or it does not exist yet)."""
    target = os.path.realpath(path)
    names = 1
    for _ in range(3):                                  # a snapshot ending between the two looks: look again
        try:
            info = os.stat(target)
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode):
            return f"refusing to replace {path}: it is not a regular file"
        names = info.st_nlink
        if names <= 1 or names - sum(own(target, info) for own in OWN_NAMES) <= 1:
            return None
    if names > 1:
        return (f"refusing to replace {path}: it is a hard-linked file ({names} names share it), and replacing it "
                "would leave the other names with the old content. Change it with a shell command if that is intended")
    return None


def _copy_xattrs(source: Path, fd: int) -> None:
    """Copies the extended attributes (Linux; ACLs live there too). Best effort: unreadable ones are skipped."""
    if not hasattr(os, "listxattr"):
        return
    try:
        names = os.listxattr(source)
    except OSError:
        return
    for name in names:
        try:
            os.setxattr(fd, name, os.getxattr(source, name))
        except OSError:
            continue


def _same_version(a: os.stat_result, b: os.stat_result) -> bool:
    """The number of names is not compared: a run's snapshot may start or end meanwhile (replace_problem judges them)."""
    return (a.st_dev, a.st_ino, a.st_size, a.st_mtime_ns) == (b.st_dev, b.st_ino, b.st_size, b.st_mtime_ns)


def atomic_write(path: Path | str, data: bytes | str, encoding: str = "utf-8") -> Path:
    """Replaces (or creates) the file atomically; returns the real path written. Raises AtomicWriteError/OSError."""
    payload = data.encode(encoding) if isinstance(data, str) else bytes(data)
    target = Path(os.path.realpath(path))
    problem = replace_problem(target)
    if problem:
        raise AtomicWriteError(problem)
    try:
        before = os.stat(target)
    except FileNotFoundError:
        before = None
    try:
        fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=TEMP_SUFFIX, dir=target.parent)
    except PermissionError:
        if before is not None and os.access(target, os.W_OK):
            target.write_bytes(payload)                     # read-only folder, writable file: in place as before
            return target
        raise
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            # Windows (Python < 3.13) has no fchmod / fchown: a mode means only the read-only bit there, skipped
            if before is not None:
                if hasattr(os, "fchmod"):
                    os.fchmod(handle.fileno(), stat.S_IMODE(before.st_mode))
                try:
                    os.fchown(handle.fileno(), before.st_uid, before.st_gid)
                except (OSError, AttributeError):
                    pass                                    # not permitted (file of another user): keep ours
                _copy_xattrs(target, handle.fileno())
            elif hasattr(os, "fchmod"):
                os.fchmod(handle.fileno(), 0o666 & ~_umask())
            os.fsync(handle.fileno())
        if before is not None:
            # Last check (ds4): somebody replaced the file while we were writing
            try:
                now = os.stat(target)
            except FileNotFoundError:
                now = None
            if now is None or not _same_version(before, now) or replace_problem(target):
                raise AtomicWriteError(f"file changed while writing; read it again: {path}")
        note_written(target, not payload)
        os.replace(temp_name, target)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    sweep_stale_temps(target)
    try:
        directory = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except OSError:
        pass
    return target


def note_written(path: Path | str, empty: bool = False) -> None:
    """The file is there on purpose, with this content: a run's snapshot neither empties nor forgets it."""
    for note in WROTE:
        note(str(path), empty)


def note_removed(path: Path | str) -> None:
    """The file or folder goes on purpose: the snapshot of a run in progress must not bring it back at its end."""
    name = os.path.join(os.path.realpath(os.path.dirname(os.path.abspath(path))), os.path.basename(path))
    for note in REMOVED:
        note(name)


def remove_file(path: Path) -> None:
    """Removes a project file for an edit, an undo or a merge (missing is fine), also while tests run in parallel."""
    note_removed(path)
    try:
        path.unlink(missing_ok=True)
    except OSError:
        note_written(os.path.realpath(path))
        raise


def sweep_stale_temps(target: Path, now: float | None = None) -> int:
    """Removes the temporary files of `target` (".<name>.*.carlegid-tmp" beside it) older than STALE_TEMP_S: a
    crash's leftovers. A fresh one (another writer of the same file, right now) is kept. Returns how many."""
    import time

    now = time.time() if now is None else now
    prefix, removed = f".{target.name}.", 0
    try:
        entries = list(os.scandir(target.parent))
    except OSError:
        return 0
    for entry in entries:
        if not (entry.name.startswith(prefix) and entry.name.endswith(TEMP_SUFFIX)):
            continue
        try:
            if entry.is_file(follow_symlinks=False) and now - entry.stat(follow_symlinks=False).st_mtime > STALE_TEMP_S:
                os.unlink(entry.path)
                removed += 1
        except OSError:
            pass
    if removed:
        logger.info("Removed %d stale temporary file(s) of %s left by an interrupted write", removed, target.name)
    return removed


def keep_unreadable(path: Path, error: Exception) -> None:
    """A copy of a store file that cannot be read, next to it, before it is rewritten (once: never overwritten).
    Every JSON store calls it before writing over a file it could not read (behaviour profiles, output
    styles, the steering models)."""
    copy = path.with_name(path.name + ".unreadable")
    try:
        if path.is_file() and not copy.exists():
            import shutil
            shutil.copy2(path, copy)
        logger.warning("%s not readable (%s): a copy is kept as %s", path, error, copy.name)
    except OSError as exc:
        logger.warning("%s not readable (%s) and not copied aside: %s", path, error, exc)
