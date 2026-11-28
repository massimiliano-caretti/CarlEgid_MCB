"""
The backends of the safe extractor (Python zipfile / tarfile / single streams, and the 7z, bsdtar, unrar, unar,
py7zr programs and modules), in the order backends_for() tries them, and what to install when none is there. Part
of engine/tools/files/inspect.py (which re-exports every name).
"""

from __future__ import annotations

import json
import lzma
import os
import re
import shutil
import stat
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Iterator

from engine.core.platform.program_paths import which
from engine.formats.common.budget import ArchiveError, ArchiveMember, ArchiveUnsafe, member_target, zip_kind, zip_members
from engine.tools.files import archive_programs
from engine.tools.files.archive_formats import (ArchiveFormat, ExtractionReport, _Budget, _is_root_entry, archive_stem,
                                               _skippable)
from engine.tools.files.archive_programs import (DECOMPRESSORS, LISTING_TIMEOUT_S, _close_stream, _Decompressor,
                                                _program, _run_listing, _run_watched)


# --------------------------------------------------------------------------- #
# Backends
# --------------------------------------------------------------------------- #

class _Backend:
    """One way to list and extract an archive (a Python module or a program)."""

    name = ""

    def available(self) -> bool:
        return True

    def list(self, path: Path) -> list[ArchiveMember]:
        raise NotImplementedError

    def extract(self, path: Path, members: list[ArchiveMember], destination: Path, budget: _Budget,
                report: ExtractionReport, timeout_s: float) -> None:
        raise NotImplementedError


def _tar_kind(info: tarfile.TarInfo) -> str:
    if info.isdir():
        return "dir"
    if info.issym() or info.islnk():
        return "link"
    return "file" if info.isfile() else "other"


def _extract_member(name: str, kind: str, opener, destination: Path, budget: _Budget, report: ExtractionReport) -> None:
    if _skippable(name) or (kind == "dir" and _is_root_entry(name)):
        return
    target = member_target(destination, name)          # raises for zip-slip, also for links and directories
    if kind == "dir":
        target.mkdir(parents=True, exist_ok=True)
        return
    if kind != "file":
        report.skipped.append(f"{name}: {'link' if kind == 'link' else 'special file'} not extracted")
        return
    source = opener()
    if source is None:
        report.skipped.append(f"{name}: unreadable")
        return
    with source:
        budget.copy(source, target, name)
    report.files.append(target)


class _ZipBackend(_Backend):
    name = "python zipfile"

    def list(self, path: Path) -> list[ArchiveMember]:
        try:
            with zipfile.ZipFile(path) as archive:
                return zip_members(archive.infolist())
        except (zipfile.BadZipFile, OSError, EOFError, ValueError) as exc:
            raise ArchiveError(f"cannot read the archive: {type(exc).__name__}: {exc}") from exc

    def extract(self, path, members, destination, budget, report, timeout_s):
        try:
            with zipfile.ZipFile(path) as archive:
                for info in archive.infolist():
                    _extract_member(info.filename, zip_kind(info), lambda i=info: archive.open(i), destination, budget, report)
        except NotImplementedError as exc:            # a compression method zipfile lacks (PPMd, zstd, deflate64...)
            raise ArchiveError(f"compression method not supported by Python's zipfile: {exc}") from exc
        except (zipfile.BadZipFile, EOFError, RuntimeError, OSError, lzma.LZMAError) as exc:
            if isinstance(exc, ArchiveError):
                raise
            raise ArchiveError(f"cannot extract the archive: {type(exc).__name__}: {exc}") from exc


class _TarBackend(_Backend):
    """tar through Python's tarfile: directly (none, gz, bz2, xz, lzma) or over a decompressed stream."""

    def __init__(self, decompressor: _Decompressor | None = None):
        self.decompressor = decompressor
        self.name = "python tarfile" + (f" + {decompressor.name}" if decompressor else "")

    def available(self) -> bool:
        return self.decompressor is None or self.decompressor.available()

    def _open(self, path: Path, timeout_s: float):
        if self.decompressor is None:
            return None, tarfile.open(path, "r:*")
        stream = self.decompressor.open(path, timeout_s)
        try:
            return stream, tarfile.open(fileobj=stream, mode="r|")
        except BaseException:
            _close_stream(stream, check=False)
            raise

    def _members(self, path: Path, timeout_s: float, visit) -> None:
        stream = None
        try:
            stream, archive = self._open(path, timeout_s)
            with archive:
                for info in archive:
                    visit(archive, info)
        except ArchiveError:
            if stream is not None:
                _close_stream(stream, check=False)
                stream = None
            raise
        except Exception as exc:                      # tarfile, the decompressors and the modules' own errors
            if stream is not None:
                _close_stream(stream, check=False)
                stream = None
            raise ArchiveError(f"cannot read the archive: {type(exc).__name__}: {exc}") from exc
        finally:
            if stream is not None:
                _close_stream(stream, check=True)

    def list(self, path: Path) -> list[ArchiveMember]:
        members: list[ArchiveMember] = []
        self._members(path, LISTING_TIMEOUT_S, lambda archive, info: members.append(ArchiveMember(info.name, info.size, _tar_kind(info))))
        return members

    def extract(self, path, members, destination, budget, report, timeout_s):
        self._members(path, timeout_s, lambda archive, info: _extract_member(
            info.name, _tar_kind(info), lambda: archive.extractfile(info), destination, budget, report))


class _SingleBackend(_Backend):
    """A single compressed file: one member named like the file without its suffix."""

    def __init__(self, decompressor: _Decompressor):
        self.decompressor = decompressor
        self.name = decompressor.name

    def available(self) -> bool:
        return self.decompressor.available()

    @staticmethod
    def member_name(path: Path) -> str:
        stem = archive_stem(path)
        return stem if stem and stem != path.name else f"{path.name}.out"

    def list(self, path: Path) -> list[ArchiveMember]:
        size = 0
        if path.name.lower().endswith(".gz") and path.stat().st_size >= 18:
            with path.open("rb") as handle:          # ISIZE: the size modulo 2^32, a hint only (the budget counts)
                handle.seek(-4, os.SEEK_END)
                size = int.from_bytes(handle.read(4), "little")
        return [ArchiveMember(self.member_name(path), size, "file", path.stat().st_size)]

    def extract(self, path, members, destination, budget, report, timeout_s):
        name = self.member_name(path)
        target = member_target(destination, name)
        stream = self.decompressor.open(path, timeout_s)
        try:
            budget.copy(stream, target, name)
        except ArchiveError:
            _close_stream(stream, check=False)
            raise
        except Exception as exc:                      # the decompressors' own errors (zlib, lzma, zstandard...)
            _close_stream(stream, check=False)
            target.unlink(missing_ok=True)
            raise ArchiveError(f"cannot decompress the file: {type(exc).__name__}: {exc}") from exc
        try:
            _close_stream(stream, check=True)
        except ArchiveError:
            target.unlink(missing_ok=True)
            raise
        report.files.append(target)


class _ProgramBackend(_Backend):
    """An external program: checked listing, extraction into a watched staging folder, verified move."""

    programs: tuple[str, ...] = ()

    def executable(self) -> str | None:
        return _program(*self.programs)

    def available(self) -> bool:
        return self.executable() is not None

    def command(self, executable: str, path: Path, staging: Path, excluded: list[ArchiveMember]) -> list[str]:
        raise NotImplementedError

    def extract(self, path, members, destination, budget, report, timeout_s):
        for member in members:
            if not (member.kind == "dir" and _is_root_entry(member.name)):
                member_target(destination, member.name)
            if member.kind in ("link", "other"):
                report.skipped.append(f"{member.name}: {'link' if member.kind == 'link' else 'special file'} not extracted")
        excluded = [m for m in members if m.kind in ("link", "other")]
        staging = Path(tempfile.mkdtemp(prefix=".extract_", dir=destination))
        try:
            _run_watched(self.command(self.executable() or self.programs[0], path, staging, excluded), staging,
                         budget.archive_bytes, budget.limits, timeout_s)
            _move_verified(staging, destination, budget, report)
        finally:
            _owner_writable(staging)
            shutil.rmtree(staging, ignore_errors=True)


def _owner_writable(folder: Path) -> None:
    """Read-only folders written by a program (an ISO's dr-xr-xr-x) made owner-writable, so files move out of them."""
    for directory, folders, _files in os.walk(folder, followlinks=False):
        for name in [*folders, ""]:
            item = os.path.join(directory, name) if name else directory
            try:
                info = os.lstat(item)
                if stat.S_ISDIR(info.st_mode) and (info.st_mode & 0o700) != 0o700:
                    os.chmod(item, info.st_mode | 0o700)
            except OSError:
                continue


def _move_verified(staging: Path, destination: Path, budget: _Budget, report: ExtractionReport) -> None:
    """Only regular files inside staging are moved into destination (links, devices and escapes dropped)."""
    _owner_writable(staging)
    root = staging.resolve()
    for directory, folders, files in os.walk(staging, followlinks=False):
        for name in sorted(files + [f for f in folders if os.path.islink(os.path.join(directory, f))]):
            item = Path(directory) / name
            relative = item.relative_to(staging).as_posix()
            info = os.lstat(item)
            if not stat.S_ISREG(info.st_mode):
                note = f"{relative}: {'link' if stat.S_ISLNK(info.st_mode) else 'special file'} not extracted"
                if note not in report.skipped:
                    report.skipped.append(note)
                continue
            if _skippable(relative) or not item.resolve().is_relative_to(root):
                continue
            try:
                target = member_target(destination, relative)
            except ArchiveUnsafe as exc:
                report.skipped.append(f"{relative}: {exc}")
                continue
            if target.is_dir():
                report.skipped.append(f"{relative}: a folder with this name exists")
                continue
            if info.st_size > budget.limits.max_member_bytes:
                raise ArchiveUnsafe(f"member too large: {relative}")
            budget.add(info.st_size, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(item, target)
            report.files.append(target)


def _parse_key_value_blocks(text: str, separator: str) -> Iterator[dict[str, str]]:
    current: dict[str, str] = {}
    for line in (text + "\n\n").splitlines():
        if not line.strip():
            if current:
                yield current
            current = {}
            continue
        key, found, value = line.partition(separator)
        if found:
            current[key.strip()] = value.strip()
    return


class _SevenZipBackend(_ProgramBackend):
    name = "7z"

    def __init__(self, programs: tuple[str, ...] = ("7z", "7za")):
        self.programs = programs
        self.name = "/".join(programs)

    def list(self, path: Path) -> list[ArchiveMember]:
        output = _run_listing([self.executable() or "7z", "l", "-slt", "-ba", "--", str(path)])
        members = []
        for current in _parse_key_value_blocks(output, " = "):
            if not current.get("Path"):
                continue
            attributes = current.get("Attributes", "")
            folder = current.get("Folder") == "+" or attributes.startswith("D")
            # Links: a "Symbolic Link" field, or a unix mode string that starts with "l" (lrwxrwxrwx)
            link = bool(current.get("Symbolic Link")) or bool(current.get("Hard Link")) or any(
                len(token) == 10 and token.startswith("l") for token in attributes.split())
            packed = current.get("Packed Size", "")
            size = current.get("Size", "")
            members.append(ArchiveMember(current["Path"], int(size) if size.isdigit() else 0,
                                         "dir" if folder else "link" if link else "file",
                                         int(packed) if packed.isdigit() and int(packed) else None))
        return members

    def command(self, executable, path, staging, excluded):
        return [executable, "x", "-y", f"-o{staging}", *[f"-x!{m.name}" for m in excluded], "--", str(path)]


# bsdtar -tv: "-rw-r--r--  0 1000   1000        6 Oct  8 16:48 name" (LC_ALL=C)
BSDTAR_LINE = re.compile(r"^([-dlhbcps?][^\s]{9})\S*\s+\d+\s+\S+\s+\S+\s+(\d+)\s+\w{3}\s+\d+\s+(?:\d{4}|\d\d:\d\d)\s(.*)$")


class _BsdtarBackend(_ProgramBackend):
    name = "bsdtar"
    programs = ("bsdtar",)

    def list(self, path: Path) -> list[ArchiveMember]:
        output = _run_listing([self.executable() or "bsdtar", "-tvf", str(path)])
        members = []
        for line in output.splitlines():
            match = BSDTAR_LINE.match(line)
            if not match:
                continue
            mode, size, name = match.groups()
            kind = {"d": "dir", "-": "file", "l": "link", "h": "link"}.get(mode[0], "other")
            if kind == "link" and " -> " in name:
                name = name.split(" -> ", 1)[0]
            elif " link to " in name:                   # hard link: "name link to target"
                name, kind = name.split(" link to ", 1)[0], "link"
            if kind == "dir" and _is_root_entry(name):
                continue
            members.append(ArchiveMember(name.rstrip("/") if kind == "dir" else name, int(size), kind))
        if not members and output.strip():
            raise ArchiveError("bsdtar listing not understood")
        return members

    def command(self, executable, path, staging, excluded):
        patterns = []
        for member in excluded:
            patterns += ["--exclude", re.sub(r"([\[\]*?\\])", r"\\\1", member.name)]
        # bsdtar refuses '..' and absolute paths and never extracts through links unless -P is given
        return [executable, "-x", "--no-same-owner", "-f", str(path), "-C", str(staging), *patterns]


class _UnrarBackend(_ProgramBackend):
    name = "unrar"
    programs = ("unrar",)

    def list(self, path: Path) -> list[ArchiveMember]:
        output = _run_listing([self.executable() or "unrar", "lta", "-p-", "--", str(path)])
        members = []
        for current in _parse_key_value_blocks(output, ": "):
            if not current.get("Name"):
                continue
            kind_text = current.get("Type", "").lower()
            attributes = current.get("Attributes", "")
            kind = ("dir" if "directory" in kind_text or attributes.startswith("d")
                    else "link" if "link" in kind_text or "junction" in kind_text or attributes.startswith("l") else "file")
            size, packed = current.get("Size", ""), current.get("Packed size", "")
            members.append(ArchiveMember(current["Name"], int(size) if size.isdigit() else 0, kind,
                                         int(packed) if packed.isdigit() and int(packed) else None))
        return members

    def command(self, executable, path, staging, excluded):
        return [executable, "x", "-o+", "-y", "-p-", *[f"-x{m.name}" for m in excluded], "--", str(path), f"{staging}/"]


class _UnarBackend(_ProgramBackend):
    """The Unarchiver (lsar / unar): no exclusion option, so archives with links are left to the next backend."""

    name = "unar"
    programs = ("unar",)

    def available(self) -> bool:
        return bool(which("unar") and which("lsar"))

    def list(self, path: Path) -> list[ArchiveMember]:
        try:
            data = json.loads(_run_listing([which("lsar") or "lsar", "-j", "--", str(path)]))
        except ValueError as exc:
            raise ArchiveError(f"lsar listing not understood: {exc}") from exc
        members = []
        for entry in data.get("lsarContents") or []:
            link = bool(entry.get("XADLinkDestination") or entry.get("XADIsLink") or entry.get("XADIsHardLink"))
            kind = "dir" if entry.get("XADIsDirectory") else "link" if link else "file"
            members.append(ArchiveMember(str(entry.get("XADFileName") or ""), int(entry.get("XADFileSize") or 0), kind,
                                         int(entry.get("XADCompressedSize") or 0) or None))
        return members

    def extract(self, path, members, destination, budget, report, timeout_s):
        if any(m.kind in ("link", "other") for m in members):
            raise ArchiveError("unar cannot leave the links out")
        super().extract(path, members, destination, budget, report, timeout_s)

    def command(self, executable, path, staging, excluded):
        return [executable, "-q", "-f", "-D", "-o", str(staging), "--", str(path)]


class _Py7zrBackend(_ProgramBackend):
    """The py7zr module (only when installed in the engine's Python): extraction in a child process, watched."""

    name = "py7zr module"
    programs = (sys.executable,)

    def available(self) -> bool:
        return archive_programs._module("py7zr")

    def list(self, path: Path) -> list[ArchiveMember]:
        import py7zr

        try:
            with py7zr.SevenZipFile(path, "r") as archive:
                entries = archive.list()
        except Exception as exc:                      # py7zr raises its own exception types
            raise ArchiveError(f"py7zr cannot read the archive: {type(exc).__name__}: {exc}") from exc
        return [ArchiveMember(entry.filename, int(entry.uncompressed or 0),
                              "dir" if entry.is_directory else "link" if getattr(entry, "is_symlink", False) else "file",
                              int(entry.compressed) if getattr(entry, "compressed", None) else None) for entry in entries]

    def command(self, executable, path, staging, excluded):
        script = ("import sys, py7zr\n"
                  "skip = set(sys.argv[3:])\n"
                  "with py7zr.SevenZipFile(sys.argv[1], 'r') as a:\n"
                  "    names = [n for n in a.getnames() if n not in skip]\n"
                  "with py7zr.SevenZipFile(sys.argv[1], 'r') as a:\n"
                  "    a.extract(path=sys.argv[2], targets=names)\n")
        return [executable, "-I", "-c", script, str(path), str(staging), *[m.name for m in excluded]]


def backends_for(fmt: ArchiveFormat) -> list[_Backend]:
    """The backends that can read a format, in order of preference (missing programs included: see available())."""
    if fmt.family == "zip":
        return [_ZipBackend(), _SevenZipBackend(), _BsdtarBackend()]
    if fmt.family == "tar":
        if fmt.codec in ("", "gz", "bz2", "xz", "lzma"):
            return [_TarBackend(), _BsdtarBackend()]
        return [*[_TarBackend(d) for d in DECOMPRESSORS.get(fmt.codec, [])], _BsdtarBackend()]
    if fmt.family == "single":
        return [_SingleBackend(d) for d in DECOMPRESSORS.get(fmt.codec, [])]
    if fmt.label == "7z":
        return [_SevenZipBackend(("7z", "7za", "7zr")), _Py7zrBackend(), _BsdtarBackend()]
    if fmt.label == "rar":
        return [_UnrarBackend(), _UnarBackend(), _SevenZipBackend(), _BsdtarBackend()]
    if fmt.label in BSDTAR_FIRST:                 # libarchive lists them as plain files (7z adds e.g. xar's [TOC].xml)
        return [_BsdtarBackend(), _SevenZipBackend()]
    return [_SevenZipBackend(), _BsdtarBackend()]


BSDTAR_FIRST = {"iso", "cpio", "xar", "ar", "deb", "rpm", "lha", "cab"}


INSTALL_HINTS = {
    "7z": "7-Zip (the 7z program: p7zip-full / 7zip), bsdtar (libarchive-tools) or the Python package py7zr",
    "rar": "unrar, unar (The Unarchiver) or 7-Zip with RAR support (7z)",
    "zst": "zstd (or the Python package zstandard), or bsdtar",
    "lz4": "lz4 (or the Python package lz4), or bsdtar",
    "Z": "gzip (it provides uncompress) or bsdtar",
    "lz": "lzip or bsdtar",
}


def _install_hint(fmt: ArchiveFormat) -> str:
    return INSTALL_HINTS.get(fmt.label) or INSTALL_HINTS.get(fmt.codec) or "7-Zip (7z) or bsdtar (libarchive-tools)"


def missing_backend_message(fmt: ArchiveFormat) -> str:
    return f"no program on this computer can open .{fmt.label} files: install {_install_hint(fmt)}"


def failure_message(fmt: ArchiveFormat, errors: list[str], skipped: list[str]) -> str:
    """Why no backend read the archive: the errors of those tried and, when some were not installed, what to install
    (a zip whose compression method Python lacks, with no 7z, must say that 7z would read it)."""
    if not errors:
        return missing_backend_message(fmt)
    text = "; ".join(errors[-3:])
    if skipped:
        text += f"; not tried, not installed: {', '.join(dict.fromkeys(skipped))} (install {_install_hint(fmt)})"
    return text
