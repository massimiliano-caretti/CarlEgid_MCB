"""
Archive formats and backends (engine/tools/files/inspect.py): real small archives written by the tests, opened
through every backend this machine has (a case is skipped only when its program is missing), the fallback order,
the safety model kept for the program backends (links, zip-slip, bombs: never retried with another backend), the
message naming what to install, inspect_file / summarize_document / extract_archive on the new formats and the
doctor check of the backends.
"""

from __future__ import annotations

import asyncio
import bz2
import gzip
import io
import lzma
import os
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

from engine.core.platform import program_paths

from engine.tools.files import archive_programs
from engine.tools.files import inspect as at

needs_7z = pytest.mark.skipif(not shutil.which("7z"), reason="7z not installed")
needs_bsdtar = pytest.mark.skipif(not shutil.which("bsdtar"), reason="bsdtar not installed")
needs_zstd = pytest.mark.skipif(not shutil.which("zstd"), reason="zstd not installed")
needs_lz4 = pytest.mark.skipif(not shutil.which("lz4"), reason="lz4 not installed")
needs_Z = pytest.mark.skipif(not (shutil.which("uncompress") or shutil.which("gzip")), reason="no .Z decompressor")
FILES = {"docs/readme.txt": b"hello archive\n", "data/table.csv": b"a,b\n1,2\n"}


def write_tree(root: Path, files: dict[str, bytes] = FILES) -> Path:
    for name, data in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return root


def tar_bytes(files: dict[str, bytes] = FILES) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def lzw_compress(data: bytes) -> bytes:
    """A valid .Z stream (compress) made of literal 9-bit codes only (short inputs)."""
    assert len(data) < 250
    out, bits, count = bytearray(b"\x1f\x9d\x90"), 0, 0
    for byte in data:
        bits |= byte << count
        count += 9
        while count >= 8:
            out.append(bits & 0xFF)
            bits >>= 8
            count -= 8
    if count:
        out.append(bits & 0xFF)
    return bytes(out)


def extracted(report: at.ExtractionReport, root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in report.files}


def run_program(*command, cwd=None):
    subprocess.run(list(command), cwd=cwd, check=True, capture_output=True)


# --------------------------------------------------------------------------- #
# Formats and backends
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("suffix", [".zip", ".jar", ".whl", ".apk", ".epub", ".cbz"])
def test_zip_family_with_the_standard_library(tmp_path, suffix):
    archive = tmp_path / f"pack{suffix}"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as handle:
        for name, data in FILES.items():
            handle.writestr(name, data)
    report = at.safe_extract(archive, tmp_path / "out")
    assert report.backend == "python zipfile" and extracted(report, tmp_path / "out") == FILES


def test_zipx_lzma_with_the_standard_library(tmp_path):
    archive = tmp_path / "pack.zipx"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_LZMA) as handle:
        for name, data in FILES.items():
            handle.writestr(name, data)
    assert extracted(at.safe_extract(archive, tmp_path / "out"), tmp_path / "out") == FILES


@needs_7z
def test_zipx_method_unknown_to_python_falls_back_to_7z(tmp_path):
    big = {name: data * 2000 for name, data in FILES.items()}
    write_tree(tmp_path / "src", big)
    archive = tmp_path / "ppmd.zipx"
    run_program("7z", "a", "-tzip", "-mm=PPMd", str(archive), "docs", "data", cwd=tmp_path / "src")
    with zipfile.ZipFile(archive) as handle:
        if {info.compress_type for info in handle.infolist() if not info.is_dir()} != {98}:
            pytest.skip("this 7z did not write PPMd members")
    report = at.safe_extract(archive, tmp_path / "out")
    assert report.backend.startswith("7z") and extracted(report, tmp_path / "out") == big


@pytest.mark.parametrize("suffix, mode", [(".tar", "w"), (".tar.gz", "w:gz"), (".tgz", "w:gz"), (".tar.bz2", "w:bz2"),
                                          (".tbz2", "w:bz2"), (".tar.xz", "w:xz"), (".txz", "w:xz")])
def test_tar_family_with_the_standard_library(tmp_path, suffix, mode):
    archive = tmp_path / f"pack{suffix}"
    with tarfile.open(archive, mode) as tar:
        for name, data in FILES.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    report = at.safe_extract(archive, tmp_path / "out")
    assert report.backend == "python tarfile" and extracted(report, tmp_path / "out") == FILES


def test_tar_lzma(tmp_path):
    archive = tmp_path / "pack.tar.lzma"
    archive.write_bytes(lzma.compress(tar_bytes(), format=lzma.FORMAT_ALONE))
    assert extracted(at.safe_extract(archive, tmp_path / "out"), tmp_path / "out") == FILES


@pytest.mark.parametrize("suffix, compress", [(".gz", gzip.compress), (".bz2", bz2.compress), (".xz", lzma.compress),
                                              (".lzma", lambda d: lzma.compress(d, format=lzma.FORMAT_ALONE))])
def test_single_compressed_files_with_the_standard_library(tmp_path, suffix, compress):
    archive = tmp_path / f"notes.txt{suffix}"
    archive.write_bytes(compress(b"single file\n"))
    report = at.safe_extract(archive, tmp_path / "out")
    assert extracted(report, tmp_path / "out") == {"notes.txt": b"single file\n"}
    assert at.list_archive(archive)[0].name == "notes.txt"


@needs_zstd
def test_zstd_tar_and_single_file(tmp_path):
    (tmp_path / "pack.tar").write_bytes(tar_bytes())
    run_program("zstd", "-q", str(tmp_path / "pack.tar"), "-o", str(tmp_path / "pack.tar.zst"))
    report = at.safe_extract(tmp_path / "pack.tar.zst", tmp_path / "out")
    assert extracted(report, tmp_path / "out") == FILES and "zst" in report.backend
    (tmp_path / "one.txt").write_bytes(b"zstd single\n")
    run_program("zstd", "-q", str(tmp_path / "one.txt"), "-o", str(tmp_path / "one.txt.zst"))
    assert extracted(at.safe_extract(tmp_path / "one.txt.zst", tmp_path / "o2"), tmp_path / "o2") == {"one.txt": b"zstd single\n"}


@needs_lz4
def test_lz4_tar_and_single_file(tmp_path):
    (tmp_path / "pack.tar").write_bytes(tar_bytes())
    run_program("lz4", "-q", str(tmp_path / "pack.tar"), str(tmp_path / "pack.tar.lz4"))
    assert extracted(at.safe_extract(tmp_path / "pack.tar.lz4", tmp_path / "out"), tmp_path / "out") == FILES
    (tmp_path / "one.txt").write_bytes(b"lz4 single\n")
    run_program("lz4", "-q", str(tmp_path / "one.txt"), str(tmp_path / "one.txt.lz4"))
    assert extracted(at.safe_extract(tmp_path / "one.txt.lz4", tmp_path / "o2"), tmp_path / "o2") == {"one.txt": b"lz4 single\n"}


@needs_Z
def test_unix_compress_Z(tmp_path):
    archive = tmp_path / "old.txt.Z"
    archive.write_bytes(lzw_compress(b"compressed with compress\n"))
    report = at.safe_extract(archive, tmp_path / "out")
    assert extracted(report, tmp_path / "out") == {"old.txt": b"compressed with compress\n"}


@needs_7z
def test_7z_with_the_program(tmp_path):
    write_tree(tmp_path / "src")
    run_program("7z", "a", str(tmp_path / "pack.7z"), "docs", "data", cwd=tmp_path / "src")
    report = at.safe_extract(tmp_path / "pack.7z", tmp_path / "out")
    assert report.backend.startswith("7z") and extracted(report, tmp_path / "out") == FILES


@needs_7z
@needs_bsdtar
def test_7z_falls_back_to_bsdtar_without_7z(tmp_path, monkeypatch):
    write_tree(tmp_path / "src")
    run_program("7z", "a", str(tmp_path / "pack.7z"), "docs", "data", cwd=tmp_path / "src")
    real_which = shutil.which
    monkeypatch.setattr(at.shutil, "which", lambda name, *a, **k: None if name.startswith("7z") else real_which(name, *a, **k))
    monkeypatch.setattr(archive_programs, "_module", lambda name: False)              # no py7zr either
    report = at.safe_extract(tmp_path / "pack.7z", tmp_path / "out")
    assert report.backend == "bsdtar" and extracted(report, tmp_path / "out") == FILES


@needs_bsdtar
@pytest.mark.parametrize("suffix, fmt", [(".iso", "iso9660"), (".cpio", "cpio"), (".xar", "xar")])
def test_formats_read_by_bsdtar_or_7z(tmp_path, suffix, fmt):
    write_tree(tmp_path / "src")
    archive = tmp_path / f"pack{suffix}"
    run_program("bsdtar", "-cf", str(archive), "--format", fmt, "docs", "data", cwd=tmp_path / "src")
    report = at.safe_extract(archive, tmp_path / "out")
    assert extracted(report, tmp_path / "out") == FILES


@needs_bsdtar
def test_deb_like_ar_archive(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "control.txt").write_bytes(b"Package: demo\n")
    run_program("bsdtar", "-cf", str(tmp_path / "demo.deb"), "--format", "ar", "control.txt", cwd=tmp_path / "src")
    report = at.safe_extract(tmp_path / "demo.deb", tmp_path / "out")
    assert extracted(report, tmp_path / "out") == {"control.txt": b"Package: demo\n"}


@pytest.mark.skipif(not shutil.which("rar") or not (shutil.which("unrar") or shutil.which("7z")), reason="rar not installed")
def test_rar(tmp_path):
    write_tree(tmp_path / "src")
    run_program("rar", "a", "-r", str(tmp_path / "pack.rar"), "docs", "data", cwd=tmp_path / "src")
    assert extracted(at.safe_extract(tmp_path / "pack.rar", tmp_path / "out"), tmp_path / "out") == FILES


def test_rar_listing_parsers():
    unrar = ("\nArchive: pack.rar\nDetails: RAR 5\n\n        Name: docs/readme.txt\n        Type: File\n        Size: 14\n"
             " Packed size: 14\n  Attributes: -rw-r--r--\n\n        Name: link\n        Type: Unix symbolic link\n"
             "        Size: 11\n\n        Name: docs\n        Type: Directory\n")
    members = list(at._parse_key_value_blocks(unrar, ": "))
    assert [m.get("Name") for m in members if m.get("Name")] == ["docs/readme.txt", "link", "docs"]


def test_bsdtar_listing_lines():
    sample = ["-rw-r--r--  0 1000   1000        6 Oct  8 16:48 a b.txt",
              "lrwxrwxrwx  1 1000   1000       11 Oct  8 16:48 link -> /etc/passwd",
              "-rw-rw-r--  2 1000   1000        6 Oct  8 16:48 hard link to a b.txt",
              "drwxr-xr-x  2 1000   1000     2048 Oct  8  2025 sub"]
    parsed = [at.BSDTAR_LINE.match(line).groups() for line in sample]
    assert parsed[0] == ("-rw-r--r--", "6", "a b.txt") and parsed[1][2].startswith("link -> ")
    assert parsed[3] == ("drwxr-xr-x", "2048", "sub")


# --------------------------------------------------------------------------- #
# Safety kept with every backend
# --------------------------------------------------------------------------- #

@needs_bsdtar
def test_program_backend_drops_links_and_hard_links(tmp_path):
    source = write_tree(tmp_path / "src")
    os.symlink("/etc/passwd", source / "link")
    os.link(source / "docs" / "readme.txt", source / "hard")
    run_program("bsdtar", "-cf", str(tmp_path / "pack.cpio"), "--format", "cpio", "docs", "data", "link", "hard", cwd=source)
    report = at.safe_extract(tmp_path / "pack.cpio", tmp_path / "out")
    names = {p.relative_to(tmp_path / "out").as_posix() for p in report.files}
    assert "link" not in names and not (tmp_path / "out" / "link").is_symlink()
    assert any("link not extracted" in note for note in report.skipped)


@needs_bsdtar
def test_zip_slip_through_a_program_backend_is_refused_without_fallback(tmp_path, monkeypatch):
    archive = tmp_path / "evil.cpio"
    write_tree(tmp_path / "src")
    run_program("bsdtar", "-cf", str(archive), "--format", "cpio", "-s", ",^docs,../../escape,", "docs", cwd=tmp_path / "src")
    tried = []
    original = at._BsdtarBackend.list

    def counting(self, path):
        tried.append(self.name)
        return original(self, path)

    monkeypatch.setattr(at._BsdtarBackend, "list", counting)
    monkeypatch.setattr(at, "backends_for", lambda fmt: [at._BsdtarBackend(), at._BsdtarBackend()])
    with pytest.raises(at.ArchiveUnsafe, match="unsafe path"):
        at.safe_extract(archive, tmp_path / "out")
    assert tried == ["bsdtar"]                                  # a safety refusal never tries the next backend
    assert not (tmp_path / "escape").exists() and not (tmp_path.parent / "escape").exists()


@needs_zstd
def test_bomb_through_a_program_decompressor_is_stopped(tmp_path):
    raw = tmp_path / "zeros.bin"
    raw.write_bytes(b"\0" * (8 * 1024 * 1024))
    run_program("zstd", "-q", "-19", str(raw), "-o", str(tmp_path / "zeros.bin.zst"))
    limits = at.ArchiveLimits(max_member_bytes=10 ** 9, max_total_bytes=10 ** 9, max_ratio=50.0, ratio_floor_bytes=1024 * 1024)
    with pytest.raises(at.ArchiveUnsafe, match="ratio"):
        at.safe_extract(tmp_path / "zeros.bin.zst", tmp_path / "out", limits)
    assert not any((tmp_path / "out").iterdir())


@pytest.mark.skipif(not shutil.which("sleep"), reason="no sleep program")
def test_a_decompressor_past_its_time_limit_is_a_final_refusal():
    stream = at._ProgramStream([shutil.which("sleep"), "5"], 0.3)
    assert stream.read() == b""                                  # killed by its timer: end of the stream
    with pytest.raises(at.ArchiveUnsafe, match="timed out"):
        at._close_stream(stream, check=True)


def test_missing_backend_names_what_to_install(tmp_path, monkeypatch):
    archive = tmp_path / "pack.7z"
    archive.write_bytes(b"7z\xbc\xaf\x27\x1c" + b"\0" * 32)
    monkeypatch.setattr(at.shutil, "which", lambda *a, **k: None)
    monkeypatch.setattr(program_paths, "extra_program_dirs", lambda: [])   # nor a program in the extra folders
    monkeypatch.setattr(archive_programs, "_module", lambda name: False)
    with pytest.raises(at.ArchiveError, match="install 7-Zip"):
        at.safe_extract(archive, tmp_path / "out")
    rar = tmp_path / "pack.rar"
    rar.write_bytes(b"Rar!\x1a\x07\x01\x00")
    with pytest.raises(at.ArchiveError, match="unrar"):
        at.list_archive(rar)


def test_format_detection():
    assert at.archive_format(Path("a.tar.gz")).label == "tar.gz"
    assert at.archive_format(Path("a.tar.zst")).codec == "zst"
    assert at.archive_format(Path("photo.JPG")) is None and at.archive_format(Path("report.docx")) is None
    assert at.archive_format(Path("model.3mf")) is None                     # a zip, but a 3D model
    assert at.is_safe_archive(Path("x.rar")) and at.is_safe_archive(Path("x.iso")) and not at.is_safe_archive(Path("x.gz"))
    assert at.is_compressed_file(Path("reads.fastq.gz"))
    assert at.archive_stem(Path("pack.tar.zst")) == "pack"


def test_extensionless_archive_detected_by_content(tmp_path):
    blob = tmp_path / "download"
    with zipfile.ZipFile(blob, "w") as handle:
        handle.writestr("a.txt", "x")
    assert at.archive_format(blob).family == "zip"
    assert extracted(at.safe_extract(blob, tmp_path / "out"), tmp_path / "out") == {"a.txt": b"x"}


def test_archive_backends_listing_and_doctor_check():
    from engine.maintenance import doctor

    rows = {row["name"]: row for row in at.archive_backends()}
    assert rows["python zipfile / tarfile / gzip / bz2 / lzma"]["available"] is True
    assert rows["7z"]["available"] == bool(shutil.which("7z") or shutil.which("7za") or shutil.which("7zr"))
    result = doctor.archive_check()
    assert result["id"] == "archives" and result["status"] in ("ok", "warn") and "Available" in result["detail"]


# --------------------------------------------------------------------------- #
# The tools on the new formats
# --------------------------------------------------------------------------- #

def make_context(services, conversation_id="arch3"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


@needs_zstd
def test_inspect_file_opens_tar_zst_and_lz4_singles(services, tmp_path, monkeypatch):
    from engine.tools.framework.base import ToolResult

    (tmp_path / "pack.tar").write_bytes(tar_bytes())
    run_program("zstd", "-q", str(tmp_path / "pack.tar"), "-o", str(tmp_path / "pack.tar.zst"))
    inspected = []

    async def fake_inspect(self, path, arguments, context):
        inspected.append(path.name)
        return ToolResult(f"inspected {path.name}")

    monkeypatch.setattr(at.InspectFileTool, "_inspect_path", fake_inspect)
    result = asyncio.run(at.InspectFileTool().run({"path": str(tmp_path / "pack.tar.zst")}, make_context(services)))
    assert result.ok and "ARCHIVE: pack.tar.zst" in result.output and set(inspected) == {"readme.txt", "table.csv"}
    # a .csv.gz stays with the inspector helper (it reads compressed tables itself)
    (tmp_path / "t.csv.gz").write_bytes(gzip.compress(b"a,b\n1,2\n"))
    inspected.clear()
    asyncio.run(at.InspectFileTool().run({"path": str(tmp_path / "t.csv.gz")}, make_context(services)))
    assert inspected == ["t.csv.gz"]


@needs_bsdtar
def test_extract_archive_tool_on_an_iso(services, tmp_path):
    write_tree(tmp_path / "src")
    run_program("bsdtar", "-cf", str(tmp_path / "disk.iso"), "--format", "iso9660", "docs", "data", cwd=tmp_path / "src")
    context = make_context(services)
    result = asyncio.run(at.ExtractArchiveTool().run({"path": str(tmp_path / "disk.iso")}, context))
    assert result.ok and "Extracted 2 files" in result.output
    assert (context.workspace / "extracted" / "disk" / "docs" / "readme.txt").read_bytes() == FILES["docs/readme.txt"]


def test_summarize_document_reads_a_compressed_single_document(services, tmp_path, monkeypatch):
    from engine.tools.framework.base import ToolResult
    from engine.tools.media.understanding import SummarizeDocumentTool

    (tmp_path / "notes.md.xz").write_bytes(lzma.compress(b"# Notes\nbody"))
    read = []

    async def fake_read(self, path, arguments, context):
        read.append(path.name)
        return ToolResult(f"summary of {path.name}")

    monkeypatch.setattr(SummarizeDocumentTool, "_read", fake_read)
    result = asyncio.run(SummarizeDocumentTool().run({"path": str(tmp_path / "notes.md.xz")}, make_context(services)))
    assert result.ok and read == ["notes.md"] and "summary of notes.md" in result.output
