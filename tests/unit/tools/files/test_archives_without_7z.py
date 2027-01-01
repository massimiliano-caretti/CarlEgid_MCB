"""
Archives on a computer without 7z (TODO T39): real small archives written in tmp, then every program hidden (an empty
PATH, no extra program folders, no py7zr) for the safe extractor (engine/tools/files/inspect.py). zip, tar.gz,
tar.xz, tar.bz2 and single .gz files open with Python alone; a 7z, a zip whose compression method Python lacks and a
truncated archive give an ArchiveError that names the cause and what to install, never another exception; the
tools answer with that message. A 7z made by py7zr is read through py7zr when it is installed. RAR is not covered.
"""

from __future__ import annotations

import asyncio
import gzip
import io
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

from engine.core.platform import program_paths
from engine.tools.files import archive_programs
from engine.tools.files import inspect as at

FILES = {"docs/readme.txt": b"plain text, repeated " * 40, "data/table.csv": b"a,b\n1,2\n3,4\n"}


def tar_archive(path: Path, mode: str) -> Path:
    with tarfile.open(path, mode) as tar:
        for name, data in FILES.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path


def zip_archive(path: Path) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as handle:
        for name, data in FILES.items():
            handle.writestr(name, data)
    return path


def seven_zip(tmp_path: Path, *arguments: str) -> Path:
    """An archive written by the real 7z before the programs are hidden (skipped when 7z is missing)."""
    if not shutil.which("7z"):
        pytest.skip("7z not installed: no real 7z archive to write")
    source = tmp_path / "src"
    for name, data in FILES.items():
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_bytes(data)
    subprocess.run(["7z", "a", *arguments, "docs", "data"], cwd=source, check=True, capture_output=True)
    return Path(arguments[-1])


def extracted(report: at.ExtractionReport, root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in report.files}


def hide_programs(monkeypatch, tmp_path: Path, keep_py7zr: bool = False) -> None:
    empty = tmp_path / "no-programs"
    empty.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.setattr(program_paths, "extra_program_dirs", lambda: [])
    if not keep_py7zr:
        monkeypatch.setattr(archive_programs, "_module", lambda name: False)
    assert at.which("7z") is None and at.which("bsdtar") is None


@pytest.mark.parametrize(("suffix", "mode"), [(".tar.gz", "w:gz"), (".tar.xz", "w:xz"), (".tar.bz2", "w:bz2"),
                                              (".tar", "w")])
def test_tar_family_opens_with_python_alone(tmp_path, monkeypatch, suffix, mode):
    archive = tar_archive(tmp_path / f"pack{suffix}", mode)
    hide_programs(monkeypatch, tmp_path)
    assert {m.name for m in at.list_archive(archive) if m.kind == "file"} == set(FILES)
    report = at.safe_extract(archive, tmp_path / "out")
    assert report.backend == "python tarfile" and extracted(report, tmp_path / "out") == FILES


def test_zip_and_single_gz_open_with_python_alone(tmp_path, monkeypatch):
    archive = zip_archive(tmp_path / "pack.zip")
    single = tmp_path / "notes.txt.gz"
    single.write_bytes(gzip.compress(b"one line\n"))
    hide_programs(monkeypatch, tmp_path)
    report = at.safe_extract(archive, tmp_path / "out")
    assert report.backend == "python zipfile" and extracted(report, tmp_path / "out") == FILES
    report = at.safe_extract(single, tmp_path / "single")
    assert [p.read_bytes() for p in report.files] == [b"one line\n"]


def test_a_7z_without_any_reader_names_what_to_install(tmp_path, monkeypatch):
    archive = seven_zip(tmp_path, str(tmp_path / "pack.7z"))
    hide_programs(monkeypatch, tmp_path)
    for call in (lambda: at.list_archive(archive), lambda: at.safe_extract(archive, tmp_path / "out")):
        with pytest.raises(at.ArchiveError, match="no program on this computer can open .7z files: install 7-Zip"):
            call()
    assert not any((tmp_path / "out").rglob("*"))                     # nothing half written


def test_a_zip_method_python_lacks_says_7z_would_read_it(tmp_path, monkeypatch):
    archive = seven_zip(tmp_path, "-tzip", "-mm=PPMd", str(tmp_path / "ppmd.zipx"))
    with zipfile.ZipFile(archive) as handle:
        if 98 not in {info.compress_type for info in handle.infolist()}:      # PPMd (a tiny file is stored)
            pytest.skip("this 7z did not write PPMd members")
    hide_programs(monkeypatch, tmp_path)
    with pytest.raises(at.ArchiveError) as caught:
        at.safe_extract(archive, tmp_path / "out")
    message = str(caught.value)
    assert "compression method not supported" in message and "not tried, not installed: 7z" in message
    assert "install 7-Zip" in message


@pytest.mark.parametrize(("name", "make"), [
    ("cut.zip", lambda p: zip_archive(p.with_name("full.zip")).read_bytes()[:60]),
    ("cut.tar.gz", lambda p: tar_archive(p.with_name("full.tar.gz"), "w:gz").read_bytes()[:80]),
    ("cut.tar.xz", lambda p: tar_archive(p.with_name("full.tar.xz"), "w:xz").read_bytes()[:100]),
])
def test_a_truncated_archive_is_a_clear_error(tmp_path, monkeypatch, name, make):
    archive = tmp_path / name
    archive.write_bytes(make(archive))
    hide_programs(monkeypatch, tmp_path)
    for call in (lambda: at.list_archive(archive), lambda: at.safe_extract(archive, tmp_path / "out")):
        with pytest.raises(at.ArchiveError, match="cannot read the archive"):
            call()


def test_py7zr_reads_a_7z_when_installed(tmp_path, monkeypatch):
    py7zr = pytest.importorskip("py7zr")
    archive = tmp_path / "pack.7z"
    with py7zr.SevenZipFile(archive, "w") as handle:
        for name, data in FILES.items():
            handle.writef(io.BytesIO(data), name)
    hide_programs(monkeypatch, tmp_path, keep_py7zr=True)
    report = at.safe_extract(archive, tmp_path / "out")
    assert report.backend == "py7zr module" and extracted(report, tmp_path / "out") == FILES


def test_the_tools_answer_without_7z(services, tmp_path, monkeypatch):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    context = ToolContext(conversation_id="no7z", model_name="m", services=services, emit=emit)
    archive = zip_archive(tmp_path / "pack.zip")
    blocked = tmp_path / "pack.7z"
    blocked.write_bytes(b"7z\xbc\xaf\x27\x1c" + b"\0" * 32)
    hide_programs(monkeypatch, tmp_path)
    done = asyncio.run(at.ExtractArchiveTool().run({"path": str(archive)}, context))
    assert done.ok and "Extracted 2 files" in done.output
    refused = asyncio.run(at.ExtractArchiveTool().run({"path": str(blocked)}, context))
    assert not refused.ok and "install 7-Zip" in refused.output
    rows = {row["name"]: row["available"] for row in at.archive_backends()}
    assert rows["7z"] is False and rows["python zipfile / tarfile / gzip / bz2 / lzma"] is True
