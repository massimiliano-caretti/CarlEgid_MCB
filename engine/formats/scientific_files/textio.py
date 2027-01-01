"""
Bounded readers for the text formats (FASTA / FASTQ, SAM, VCF, BED / GFF, PDB, mmCIF, JCAMP...), plain or compressed
(gzip and BGZF, which is multi-member gzip, bz2, xz: chosen by the magic bytes, not by the name).

A Budget stops a scan at whichever comes first: decompressed bytes, records, or seconds. The reader keeps the
position in the file on disk (the compressed bytes consumed), so a scan that stopped early can estimate the totals
of the whole file (records seen x file size / compressed bytes read): reported as an estimate, never as a count.
Lines longer than MAX_LINE_BYTES are cut (a FASTA genome on one line is still counted by its length).
"""

from __future__ import annotations

import bz2
import gzip
import io
import lzma
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path

MAX_LINE_BYTES = 64 * 1024 * 1024


@dataclass
class Budget:
    max_bytes: int = 256 * 1024 * 1024
    max_records: int = 5_000_000
    max_seconds: float = 20.0
    started: float = field(default_factory=time.monotonic)
    stopped: str = ""                      # why the scan stopped early ("" = it read the whole file)

    def spent(self, read_bytes: int, records: int) -> bool:
        if read_bytes >= self.max_bytes:
            self.stopped = f"first {read_bytes / 1048576:.0f} MB read"
        elif records >= self.max_records:
            self.stopped = f"first {records:,} records read"
        elif time.monotonic() - self.started > self.max_seconds:
            self.stopped = f"time limit {self.max_seconds:g} s reached"
        return bool(self.stopped)


def budget_from(settings) -> Budget:
    return Budget(max_bytes=max(1, int(settings.scan_mb)) * 1024 * 1024, max_records=max(1, int(settings.max_records)),
                  max_seconds=max(0.5, float(settings.scan_seconds)))


class BoundedReader:
    """Lines (bytes, without the newline) of a possibly compressed file, with the compressed position."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.size = self.path.stat().st_size
        self._raw = open(self.path, "rb")
        magic = self._raw.read(6)
        self._raw.seek(0)
        if magic[:2] == b"\x1f\x8b":
            stream = gzip.GzipFile(fileobj=self._raw)
            self.codec = "gzip"
        elif magic[:3] == b"BZh":
            stream = bz2.BZ2File(self._raw)
            self.codec = "bz2"
        elif magic[:6] == b"\xfd7zXZ\x00":
            stream = lzma.LZMAFile(self._raw)
            self.codec = "xz"
        else:
            stream = self._raw
            self.codec = ""
        self._stream = io.BufferedReader(stream, 256 * 1024) if self.codec else stream
        self.read_bytes = 0

    def __enter__(self) -> "BoundedReader":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        try:
            self._stream.close()
        finally:
            self._raw.close()

    @property
    def position(self) -> int:
        """Bytes of the file on disk consumed so far."""
        try:
            return self._raw.tell()
        except (OSError, ValueError):
            return self.size

    def _readline(self) -> bytes:
        try:
            return self._stream.readline(MAX_LINE_BYTES)
        except (zlib.error, EOFError, lzma.LZMAError, OSError) as exc:
            raise _damaged(self.path, exc) from exc

    def lines(self):
        while True:
            line = self._readline()
            if not line:
                return
            self.read_bytes += len(line)
            if not line.endswith(b"\n"):
                # a line longer than MAX_LINE_BYTES: the rest is skipped (counted, never kept)
                while True:
                    rest = self._readline()
                    self.read_bytes += len(rest)
                    if not rest or rest.endswith(b"\n"):
                        break
            yield line.rstrip(b"\r\n")

    def read(self, size: int) -> bytes:
        try:
            data = self._stream.read(size)
        except (zlib.error, EOFError, lzma.LZMAError, OSError) as exc:
            raise _damaged(self.path, exc) from exc
        self.read_bytes += len(data)
        return data

    def estimate(self, counted: int) -> int:
        """Total records of the whole file estimated from `counted` records in the part read."""
        consumed = max(1, self.position)
        return int(round(counted * self.size / consumed)) if consumed < self.size else counted


def _damaged(path: Path, exc: Exception) -> ValueError:
    """A corrupt or truncated compressed stream (zlib.error is not an OSError): a readable ValueError."""
    from engine.formats.scientific_files import ScienceError

    return ScienceError(f"{path.name}: the compressed data is damaged or truncated ({type(exc).__name__}: {exc})")


def human_bytes(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def decode(value: bytes) -> str:
    return value.decode("utf-8", errors="replace")
