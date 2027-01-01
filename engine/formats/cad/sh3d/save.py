"""
Saving an edited home as a NEW .sh3d beside the original, which is only read: "<name> (CarlEgid 1).sh3d", then 2, 3...
(a name in use is never overwritten: the file is created exclusively).

Every entry of the original archive is copied with the same content, name, date and compression, except:
  - Home.xml       the edited one;
  - Home           left out. Sweet Home 3D 5.3+ (HomeFileRecorder with preferXmlEntry, what the application uses)
                   reads Home.xml in priority whenever it exists (DefaultHomeInputStream.readHome), so the serialised
                   Java copy would only be stale: a version older than 5.3 then refuses the file instead of opening
                   the home as it was before the edits;
  - new entries    the model and icon of an added box (numbered like Sweet Home 3D's own content).
ContentDigests is copied as it is: it lists the SHA-1 of the content entries (models, textures, icons), which are
unchanged; entries it does not list (the new ones) are accepted without a check (HomeContentContext.lookupContent).
"""

from __future__ import annotations

import re
import shutil
import zipfile
from pathlib import Path

from engine.formats.cad.sh3d.edit import EditError, EditResult, apply_operations

MAX_COPIES = 999
COPY_SUFFIX = re.compile(r"\s*\(CarlEgid \d+\)$")


def entry_names(path: Path) -> set[str]:
    with zipfile.ZipFile(path) as archive:
        return {info.filename for info in archive.infolist()}


def new_copy_path(source: Path) -> Path:
    """The first free "<name> (CarlEgid n).sh3d" beside the source (an edit of a copy counts on from its name)."""
    base = COPY_SUFFIX.sub("", source.stem)
    for number in range(1, MAX_COPIES + 1):
        candidate = source.with_name(f"{base} (CarlEgid {number}){source.suffix}")
        if not candidate.exists():
            return candidate
    raise EditError(f"{MAX_COPIES} CarlEgid copies of {base} already exist: tidy them up first")


def write_copy(source: Path, result: EditResult, target: Path) -> Path:
    """The archive written to target (created exclusively), Home.xml replaced, Home left out, new entries added."""
    with open(target, "xb") as handle, zipfile.ZipFile(source) as original, \
            zipfile.ZipFile(handle, "w") as copy:
        copy.writestr(zipfile.ZipInfo("Home.xml", date_time=_now()), result.xml.encode("utf-8"),
                      compress_type=zipfile.ZIP_DEFLATED)
        for info in original.infolist():
            if info.filename in ("Home", "Home.xml"):
                continue
            clone = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            clone.compress_type = info.compress_type
            clone.external_attr = info.external_attr
            clone.comment = info.comment
            if info.is_dir():
                copy.writestr(clone, b"")
                continue
            with original.open(info) as reader, copy.open(clone, "w", force_zip64=info.file_size > 2**31) as writer:
                shutil.copyfileobj(reader, writer, 1024 * 1024)
        for name, data in result.new_entries.items():
            copy.writestr(zipfile.ZipInfo(name, date_time=_now()), data, compress_type=zipfile.ZIP_DEFLATED)
    return target


def _now() -> tuple[int, int, int, int, int, int]:
    import time

    return time.localtime()[:6]


def edit_home(source: Path, operations: list[dict]) -> tuple[Path, list[str]]:
    """
    The operations applied to a copy of the home: (the new file, what was done). The original is opened read-only;
    the copy is read back (Home.xml well formed and readable) before it is reported, and set aside when it is not.
    """
    from engine.formats.cad.sh3d.read import Sh3dError, home_xml, read_home

    source = Path(source)
    xml = home_xml(source).decode("utf-8")
    result = apply_operations(xml, operations, entry_names(source))
    target = new_copy_path(source)
    try:
        write_copy(source, result, target)
    except FileExistsError:                                   # taken in the meantime: the next free name
        target = write_copy(source, result, new_copy_path(source))
    try:
        read_home(target)
    except Sh3dError as exc:
        broken = target.with_name(target.name + ".unreadable")
        target.rename(broken)                                 # kept for inspection, never deleted
        raise EditError(f"the edited copy did not read back ({exc}); kept as {broken.name}") from None
    return target, result.log
