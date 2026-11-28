"""The hostile-file budget (engine/formats/common/budget.py): limits, listings, bytes written, time, size, streams."""

from __future__ import annotations

import gzip
import io
import zipfile
import zlib
from pathlib import Path

import pytest

from engine.formats.common import budget as b


class _Error(Exception):
    pass


def test_archive_limits_are_the_budget():
    from engine.tools.files import inspect

    assert inspect.ArchiveLimits is b.FileBudget and inspect.DEFAULT_LIMITS == b.FileBudget()
    assert inspect.ArchiveUnsafe is b.ArchiveUnsafe and issubclass(b.ArchiveUnsafe, ValueError)
    assert inspect.check_listing is b.check_listing and inspect.member_target is b.member_target


def test_check_listing_counts_sizes_and_ratio():
    limits = b.FileBudget(max_members=3, max_member_bytes=100, max_total_bytes=150, ratio_floor_bytes=10, max_ratio=5)
    b.check_listing([b.ArchiveMember("a", 50, compressed=20), b.ArchiveMember("d", 0, "dir")], 0, limits)
    with pytest.raises(b.ArchiveUnsafe, match=r"too many members \(4 > 3\)"):
        b.check_listing([b.ArchiveMember(str(i)) for i in range(4)], 0, limits)
    with pytest.raises(b.ArchiveUnsafe, match="member too large: big"):
        b.check_listing([b.ArchiveMember("big", 101)], 0, limits)
    with pytest.raises(b.ArchiveUnsafe, match="possible archive bomb\\): bomb"):
        b.check_listing([b.ArchiveMember("bomb", 60, compressed=2)], 0, limits)
    with pytest.raises(b.ArchiveUnsafe, match="contents too large"):
        b.check_listing([b.ArchiveMember("a", 90), b.ArchiveMember("b", 90)], 0, limits)
    with pytest.raises(b.ArchiveUnsafe, match="possible archive bomb"):
        b.check_listing([b.ArchiveMember("a", 90)], 3, limits)


def test_check_written_and_depth():
    limits = b.FileBudget(max_members=2, max_total_bytes=100, max_depth=2)
    limits.check_written(100, 2, 0)
    with pytest.raises(b.ArchiveUnsafe, match=r"too many members \(over 2\)"):
        limits.check_written(1, 3, 0)
    with pytest.raises(b.ArchiveUnsafe, match="contents too large"):
        limits.check_written(101, 1, 0)
    limits.check_depth(2)
    with pytest.raises(b.ArchiveUnsafe, match="includes deeper than 2 levels"):
        limits.check_depth(3, "includes")
    b.FileBudget().check_depth(10 ** 6)                 # no depth limit set


def test_byte_budget_copy_leaves_no_partial_file(tmp_path: Path):
    budget = b.ByteBudget(b.FileBudget(max_member_bytes=10, max_total_bytes=15), archive_bytes=0)
    budget.copy(io.BytesIO(b"x" * 10), tmp_path / "a", "a")
    assert (tmp_path / "a").read_bytes() == b"x" * 10 and budget.total == 10
    with pytest.raises(b.ArchiveUnsafe, match="member too large: b"):
        budget.copy(io.BytesIO(b"y" * 11), tmp_path / "b", "b")
    assert not (tmp_path / "b").exists()
    with pytest.raises(b.ArchiveUnsafe, match="contents too large"):
        budget.add(100)


def test_zip_members_and_member_target(tmp_path: Path):
    path = tmp_path / "z.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("folder/", "")
        archive.writestr("folder/a.txt", "a" * 1000)
        link = zipfile.ZipInfo("link")
        link.external_attr = (0o120777 << 16)
        archive.writestr(link, "a.txt")
    with zipfile.ZipFile(path) as archive:
        members = b.zip_members(archive.infolist())
        simple = b.zip_members(archive.infolist(), kind=lambda info: "dir" if info.is_dir() else "file")
    assert [(m.name, m.kind) for m in members] == [("folder/", "dir"), ("folder/a.txt", "file"), ("link", "link")]
    assert members[1].size == 1000 and members[1].compressed and members[1].compressed < 1000
    assert simple[2].kind == "file"
    assert b.member_target(tmp_path, "folder/a.txt") == (tmp_path / "folder" / "a.txt").resolve()
    for bad in ("../x", "/etc/passwd", "C:/x", "a/../../x", ""):
        with pytest.raises(b.ArchiveUnsafe, match="unsafe path"):
            b.member_target(tmp_path, bad)


def test_deadline():
    now = [100.0]
    deadline = b.Deadline(5, clock=lambda: now[0])
    deadline.check("extraction")
    now[0] = 106.0
    assert deadline.expired()
    with pytest.raises(b.ArchiveUnsafe, match="extraction timed out after 5 seconds"):
        deadline.check("extraction")


def test_check_size(tmp_path: Path):
    path = tmp_path / "f.bin"
    path.write_bytes(b"x" * 10)
    assert b.check_size(path, 10) == 10
    with pytest.raises(_Error, match=r"^f.bin is larger than 0 MB$"):
        b.check_size(path, 9, _Error)
    with pytest.raises(_Error, match=r"^file too large \(10 bytes, limit 9\)$"):
        b.check_size(path, 9, _Error, "file too large ({size:,} bytes, limit {limit:,})")
    odd = tmp_path / "{x}.bin"
    odd.write_bytes(b"x" * 10)
    with pytest.raises(_Error, match=r"^\{x\}.bin is larger than 0 MB$"):
        b.check_size(odd, 9, _Error)


def test_read_capped():
    assert b.read_capped(io.BytesIO(b"abc"), 3) == b"abc"
    with pytest.raises(b.ArchiveUnsafe, match="more than 2 bytes"):
        b.read_capped(io.BytesIO(b"abc"), 2)
    with pytest.raises(_Error, match=r"^member too large: \{a\}$"):
        b.read_capped(io.BytesIO(b"abc"), 2, _Error, "member too large: {a}")


def test_bounded_inflate():
    data = b"z" * 1000
    assert b.bounded_inflate(zlib.compress(data), 1000) == data
    assert b.bounded_inflate(gzip.compress(data), 1000, gzip=True) == data
    with pytest.raises(_Error, match="the project expands beyond 999 bytes"):
        b.bounded_inflate(gzip.compress(data), 999, _Error, "the project expands beyond {limit:,} bytes", gzip=True)
