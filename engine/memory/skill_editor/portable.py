"""
Portable skills: a SKILL.md folder brought in from a local folder or a .skill / .zip archive, and any skill folder
taken out as a standard archive that the other tools (Claude Code, claude.ai, the Claude API, Codex...) load unchanged.

    read_path(path)              a folder holding SKILL.md (or the SKILL.md itself), or a .skill / .zip archive
    read_archive(data)           the archive's one skill: "<name>/SKILL.md..." (the standard layout) or SKILL.md at
                                 the root (then the folder is named after the frontmatter's name)
    renamed(package, name)       the same skill under another name (the frontmatter's `name` and the folder)
    install(package, root)       a NEW folder root/<name>, written beside it first and renamed into place: an existing
                                 skill is never overwritten (SkillExists), a failure leaves nothing behind
    folder_archive(folder)       the bytes of the standard archive of a skill folder ("<name>/..." members)

What comes in is UNTRUSTED data: every path is checked (no absolute path, no "..", no backslash, no drive letter, no
symbolic link, no encrypted member), the files and their total size are bounded (an archive's sizes are counted while
reading, not taken from its headers), and nothing is run: scripts are written as plain files without the executable
bit. Validation is strict (engine/memory/skill_spec.py): what would not load unchanged elsewhere is refused.
"""

from __future__ import annotations

import io
import os
import shutil
import stat
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from engine.core.i18n import Localizable, msg
from engine.core.ids import new_id
from engine.memory import skill_spec
from engine.memory.skill_spec import SKILL_FILE

MAX_FILES = 200
MAX_TOTAL_BYTES = 20 * 1024 * 1024
MAX_FILE_BYTES = 8 * 1024 * 1024
ARCHIVE_SUFFIXES = (".skill", ".zip")
SKIPPED_DIRS = {"__MACOSX", ".git", "__pycache__", ".svn", ".hg"}
SKIPPED_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}
ZIP_DATE = (2026, 1, 1, 0, 0, 0)          # fixed: the same skill gives the same archive


class PackageProblem(ValueError):
    """The skill cannot be read or installed: status 400 (invalid), 404 (nothing there), 409 (the name is taken)."""

    def __init__(self, status: int, message: Localizable):
        super().__init__(str(message))
        self.status, self.message = status, message


class SkillExists(PackageProblem):
    def __init__(self, name: str):
        super().__init__(409, msg("A skill named {name} already exists here: choose another name", name=name))


@dataclass
class Package:
    """One skill in memory: its folder's name and its files ({relative posix path: bytes}, SKILL.md at the root)."""

    folder: str
    files: dict[str, bytes] = field(default_factory=dict)

    @property
    def total_bytes(self) -> int:
        return sum(len(data) for data in self.files.values())

    def report(self, strict: bool = True) -> skill_spec.Report:
        return skill_spec.validate_files(self.files, self.folder, strict=strict)

    def listing(self) -> list[dict]:
        return [{"path": path, "size": len(data)} for path, data in sorted(self.files.items())]


def _too_large() -> PackageProblem:
    return PackageProblem(400, msg("The skill is too large: at most {count} files and {limit} MB", count=MAX_FILES,
                                   limit=MAX_TOTAL_BYTES // (1024 * 1024)))


def _unsafe(path: str) -> PackageProblem:
    return PackageProblem(400, msg("Unsafe path in the skill: {path}", path=path[:200]))


def safe_relative(path: str) -> bool:
    """A relative posix path inside the skill folder (no absolute path, "..", backslash, drive letter or NUL)."""
    if not path or "\\" in path or "\x00" in path or path.startswith("/") or ":" in path:
        return False
    parts = PurePosixPath(path).parts
    return all(part not in ("", ".", "..") for part in parts) and "/".join(parts) == path


def _skipped(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return any(part in SKIPPED_DIRS for part in parts[:-1]) or parts[-1] in SKIPPED_FILES


class _Budget:
    def __init__(self):
        self.files = 0
        self.bytes = 0

    def take(self, size: int) -> None:
        self.files += 1
        self.bytes += size
        if self.files > MAX_FILES or self.bytes > MAX_TOTAL_BYTES or size > MAX_FILE_BYTES:
            raise _too_large()


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def read_folder(folder: Path) -> Package:
    """The files of a skill folder (a symbolic link anywhere inside refuses it; junk such as .git is left out)."""
    if folder.is_symlink():
        raise PackageProblem(400, msg("The skill contains a symbolic link: {path}", path=folder.name))
    if not (folder / SKILL_FILE).is_file():
        raise PackageProblem(404, msg("No skill found at {path}", path=str(folder)))
    files: dict[str, bytes] = {}
    budget = _Budget()
    for current, dirs, names in os.walk(folder, followlinks=False):
        base = Path(current)
        for name in list(dirs):
            if (base / name).is_symlink():
                raise PackageProblem(400, msg("The skill contains a symbolic link: {path}",
                                              path=(base / name).relative_to(folder).as_posix()))
            if name in SKIPPED_DIRS:
                dirs.remove(name)
        dirs.sort()
        for name in sorted(names):
            path = base / name
            relative = path.relative_to(folder).as_posix()
            if path.is_symlink():
                raise PackageProblem(400, msg("The skill contains a symbolic link: {path}", path=relative))
            if _skipped(relative) or not path.is_file():
                continue
            budget.take(path.stat().st_size)
            files[relative] = path.read_bytes()
    return Package(folder=folder.name, files=files)


def _read_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo, budget: _Budget) -> bytes:
    chunks, size = [], 0
    with archive.open(info) as handle:                 # sizes counted while reading: the headers may lie
        while True:
            chunk = handle.read(64 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_FILE_BYTES or budget.bytes + size > MAX_TOTAL_BYTES:
                raise _too_large()
            chunks.append(chunk)
    budget.take(size)
    return b"".join(chunks)


def read_archive(data: bytes, fallback_name: str = "skill") -> Package:
    """The one skill of a .skill / .zip archive."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError) as exc:
        raise PackageProblem(400, msg("The archive is not a valid zip file")) from exc
    members: dict[str, bytes] = {}
    budget = _Budget()
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_FILES * 2:
            raise _too_large()
        for info in infos:
            name = info.filename
            if info.is_dir():
                if not safe_relative(name.rstrip("/")):
                    raise _unsafe(name)
                continue
            if not safe_relative(name):
                raise _unsafe(name)
            if stat.S_ISLNK(info.external_attr >> 16):
                raise PackageProblem(400, msg("The skill contains a symbolic link: {path}", path=name))
            if info.flag_bits & 0x1:
                raise PackageProblem(400, msg("The archive is not a valid zip file"))
            if _skipped(name):
                continue
            try:
                members[name] = _read_member(archive, info, budget)
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError) as exc:
                raise PackageProblem(400, msg("The archive is not a valid zip file")) from exc
    return from_members(members, fallback_name)


def from_members(members: dict[str, bytes], fallback_name: str = "skill") -> Package:
    """The skill of a set of archive members: one top folder holding SKILL.md, or SKILL.md at the root."""
    if SKILL_FILE in members:
        data, _, _ = skill_spec.split(members[SKILL_FILE].decode("utf-8", errors="replace"))
        name = (data or {}).get("name")
        folder = name if isinstance(name, str) and skill_spec.NAME_RULE.match(name) else \
            skill_spec.normalize_name(fallback_name) or "skill"
        return Package(folder=folder, files=dict(members))
    tops = {PurePosixPath(name).parts[0] for name in members}
    holding = sorted(top for top in tops if f"{top}/{SKILL_FILE}" in members)
    if len(holding) > 1:
        raise PackageProblem(400, msg("The archive holds more than one skill: import them one at a time"))
    if not holding:
        raise PackageProblem(404, msg("No skill found at {path}", path=SKILL_FILE))
    top = holding[0]
    if len(tops) > 1:
        raise PackageProblem(400, msg("Unsafe path in the skill: {path}", path=sorted(tops - {top})[0]))
    return Package(folder=top, files={name[len(top) + 1:]: data for name, data in members.items()})


def read_path(path: str) -> Package:
    """A skill from a local path: a folder (or its SKILL.md) or a .skill / .zip archive."""
    target = Path(str(path or "").strip()).expanduser()
    if not str(path or "").strip() or not target.is_absolute():
        raise PackageProblem(400, msg("Write the full path of a skill folder or of a .skill / .zip archive"))
    if target.name == SKILL_FILE and target.is_file() and not target.is_symlink():
        target = target.parent
    if target.is_dir():
        return read_folder(target)
    if target.is_file() and not target.is_symlink():
        if target.suffix.lower() not in ARCHIVE_SUFFIXES:
            raise PackageProblem(400, msg("Only .skill and .zip archives or skill folders can be imported"))
        if target.stat().st_size > MAX_TOTAL_BYTES:
            raise _too_large()
        return read_archive(target.read_bytes(), fallback_name=target.stem)
    raise PackageProblem(404, msg("No skill found at {path}", path=str(target)))


def renamed(package: Package, name: str) -> Package:
    """The skill under another name: the frontmatter's `name` changed (nothing else of the file) and the folder."""
    from engine.memory.skill_editor import skill_file

    text = package.files.get(SKILL_FILE, b"").decode("utf-8", errors="replace")
    fields = skill_file.fields_of(text)
    files = dict(package.files)
    files[SKILL_FILE] = skill_file.render(text, {**fields, "name": name}).encode("utf-8")
    return Package(folder=name, files=files)


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

def install(package: Package, root: Path) -> Path:
    """Writes the skill as a NEW folder root/<folder> (SkillExists when the name is taken); returns its path."""
    if not skill_spec.NAME_RULE.match(package.folder or ""):
        raise _unsafe(package.folder or "")
    for relative in package.files:
        if not safe_relative(relative):
            raise _unsafe(relative)
    root.mkdir(parents=True, exist_ok=True)
    target = root / package.folder
    if target.exists() or target.is_symlink():
        raise SkillExists(package.folder)
    staging = root / f".{package.folder}.incoming-{new_id()[:8]}"
    staging.mkdir()
    try:
        for relative, data in sorted(package.files.items()):
            path = staging / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as handle:            # plain files: a script is written, never made executable
                handle.write(data)
            path.chmod(0o644)
        if target.exists() or target.is_symlink():      # taken meanwhile
            raise SkillExists(package.folder)
        os.rename(staging, target)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    return target


def archive_bytes(package: Package) -> bytes:
    """The standard archive of a skill: every file under "<folder>/", fixed dates, plain file modes."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for relative, data in sorted(package.files.items()):
            info = zipfile.ZipInfo(f"{package.folder}/{relative}", date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(info, data)
    return buffer.getvalue()


def folder_archive(folder: Path) -> tuple[Package, bytes]:
    """(the package, its archive bytes) of a skill folder on disk."""
    package = read_folder(folder)
    return package, archive_bytes(package)
