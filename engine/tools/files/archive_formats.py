"""
Archive formats (by extension; by magic number only for files without one), the archive limits (the hostile-file
budget, engine/formats/common/budget.py) and the extraction report. Part of the safe extractor of
engine/tools/files/inspect.py (which re-exports every name).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from engine.formats.common.budget import DEFAULT_BUDGET, ArchiveMember, ByteBudget, FileBudget

SKIPPED_MEMBER_PARTS = ("__MACOSX",)


# --------------------------------------------------------------------------- #
# Formats
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class ArchiveFormat:
    family: str                       # zip | tar | single | multi
    label: str                        # shown in the messages: "zip", "tar.zst", "7z", "rar", "iso", "gz"...
    codec: str = ""                   # tar / single: the compression ("" = none)


def _formats() -> list[tuple[str, ArchiveFormat]]:
    table: list[tuple[str, ArchiveFormat]] = []
    for suffix in (".zip", ".zipx", ".jar", ".war", ".ear", ".aar", ".whl", ".apk", ".xpi", ".epub", ".cbz", ".nupkg", ".vsix"):
        table.append((suffix, ArchiveFormat("zip", suffix[1:])))
    tar_codecs = {"": (".tar", ".cbt"), "gz": (".tar.gz", ".tgz"), "bz2": (".tar.bz2", ".tbz2", ".tbz", ".tb2"),
                  "xz": (".tar.xz", ".txz"), "lzma": (".tar.lzma", ".tlz"), "zst": (".tar.zst", ".tar.zstd", ".tzst"),
                  "lz4": (".tar.lz4",), "Z": (".tar.z", ".taz"), "lz": (".tar.lz",)}
    for codec, suffixes in tar_codecs.items():
        table += [(suffix, ArchiveFormat("tar", f"tar.{codec}" if codec else "tar", codec)) for suffix in suffixes]
    single = {".gz": "gz", ".bz2": "bz2", ".xz": "xz", ".lzma": "lzma", ".zst": "zst", ".zstd": "zst", ".lz4": "lz4",
              ".z": "Z", ".lz": "lz"}
    table += [(suffix, ArchiveFormat("single", codec, codec)) for suffix, codec in single.items()]
    multi = {".7z": "7z", ".cb7": "7z", ".rar": "rar", ".cbr": "rar", ".iso": "iso", ".cab": "cab", ".cpio": "cpio",
             ".deb": "deb", ".ar": "ar", ".rpm": "rpm", ".xar": "xar", ".lha": "lha", ".lzh": "lha", ".arj": "arj",
             ".wim": "wim", ".dmg": "dmg", ".msi": "msi", ".chm": "chm"}
    table += [(suffix, ArchiveFormat("multi", label)) for suffix, label in multi.items()]
    return sorted(table, key=lambda item: -len(item[0]))          # longest suffix first: .tar.gz before .gz


FORMAT_SUFFIXES = _formats()
# Magic numbers, used only for files without an extension (a .docx or a .3mf is a zip too: never by content)
MAGIC = [(b"PK\x03\x04", ArchiveFormat("zip", "zip")), (b"7z\xbc\xaf\x27\x1c", ArchiveFormat("multi", "7z")),
         (b"Rar!\x1a\x07", ArchiveFormat("multi", "rar")), (b"\x1f\x8b", ArchiveFormat("single", "gz", "gz")),
         (b"BZh", ArchiveFormat("single", "bz2", "bz2")), (b"\xfd7zXZ\x00", ArchiveFormat("single", "xz", "xz")),
         (b"\x28\xb5\x2f\xfd", ArchiveFormat("single", "zst", "zst")), (b"\x04\x22\x4d\x18", ArchiveFormat("single", "lz4", "lz4")),
         (b"\x1f\x9d", ArchiveFormat("single", "Z", "Z")), (b"LZIP", ArchiveFormat("single", "lz", "lz")),
         (b"!<arch>\n", ArchiveFormat("multi", "ar")), (b"\xed\xab\xee\xdb", ArchiveFormat("multi", "rpm")),
         (b"MSCF", ArchiveFormat("multi", "cab")), (b"xar!", ArchiveFormat("multi", "xar"))]


def archive_format(path: Path) -> ArchiveFormat | None:
    """The archive format of a file from its extension (by content only when it has none), None = not an archive."""
    lower = path.name.lower()
    for suffix, fmt in FORMAT_SUFFIXES:
        if lower.endswith(suffix) and len(lower) > len(suffix):
            return fmt
    if path.suffix:
        return None
    try:
        with path.open("rb") as handle:
            head = handle.read(512)
    except OSError:
        return None
    for magic, fmt in MAGIC:
        if head.startswith(magic):
            return fmt
    if len(head) >= 262 and head[257:262] == b"ustar":
        return ArchiveFormat("tar", "tar")
    return None


def is_safe_archive(path: Path) -> bool:
    """A container of several files (zip, tar.*, 7z, rar, iso...): opened by the safe extractor, never by a parser."""
    fmt = archive_format(path)
    return fmt is not None and fmt.family != "single"


def is_compressed_file(path: Path) -> bool:
    """A single compressed file (.gz, .zst, .lz4, .Z...)."""
    fmt = archive_format(path)
    return fmt is not None and fmt.family == "single"


def archive_stem(path: Path) -> str:
    name = path.name
    for suffix, _ in FORMAT_SUFFIXES:
        if name.lower().endswith(suffix) and len(name) > len(suffix):
            return name[: -len(suffix)]
    return path.stem


# --------------------------------------------------------------------------- #
# Limits, errors, members
# --------------------------------------------------------------------------- #

ArchiveLimits = FileBudget                 # the hostile-file budget (engine/formats/common/budget.py)
DEFAULT_LIMITS = DEFAULT_BUDGET


@dataclass
class ExtractionReport:
    files: list[Path] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)      # "name: reason"
    total_bytes: int = 0
    members: list[ArchiveMember] = field(default_factory=list)
    backend: str = ""


def _is_root_entry(name: str) -> bool:
    """'.' or './' (listed by some iso / tar writers): the archive's own root folder."""
    return not [part for part in PurePosixPath(name.replace("\\", "/")).parts if part not in ("", ".")]


_Budget = ByteBudget


def _skippable(name: str) -> bool:
    return any(part in SKIPPED_MEMBER_PARTS for part in PurePosixPath(name.replace("\\", "/")).parts)
