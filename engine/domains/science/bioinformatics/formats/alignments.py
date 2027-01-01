"""
SAM / BAM / CRAM alignments: the header (references with their lengths, read groups, programs, sort order) and a
bounded scan of the reads (mapped / unmapped / duplicate / secondary / supplementary, paired, mapping quality, read
length), plus the first few reads in SAM form.

  SAM    text, plain or gzip
  BAM    BGZF (multi-member gzip), so Python's gzip reads it: the binary header ("BAM\\1", l_text, text, n_ref,
         references) and the binary records (block_size + fixed fields) are parsed here, no pysam needed
  CRAM   the file definition (version) and the first container, whose first block is the SAM header (raw, gzip,
         bzip2 or lzma); the reads are encoded against the reference and need pysam: read only when pysam is
         installed in the engine's Python, otherwise the header alone with a note
"""

from __future__ import annotations

import bz2
import lzma
import struct
import zlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.scientific_files import ScienceError
from engine.formats.scientific_files.textio import Budget, BoundedReader, decode, human_bytes

SHOWN_REFERENCES = 25
SHOWN_READS = 5
MAX_HEADER_BYTES = 64 * 1024 * 1024
MAX_REFERENCES = 5_000_000
CIGAR_OPS = "MIDNSHP=X"
SEQ_CODES = "=ACMGRSVTWYHKDBN"
FLAG_PAIRED, FLAG_UNMAPPED, FLAG_SECONDARY, FLAG_QCFAIL, FLAG_DUPLICATE, FLAG_SUPPLEMENTARY = (
    0x1, 0x4, 0x100, 0x200, 0x400, 0x800)


@dataclass
class AlignmentHeader:
    text: str = ""
    references: list[tuple[str, int]] = field(default_factory=list)


@dataclass
class ReadStats:
    reads: int = 0
    unmapped: int = 0
    secondary: int = 0
    supplementary: int = 0
    duplicate: int = 0
    qcfail: int = 0
    paired: int = 0
    mapq_sum: int = 0
    mapped_primary: int = 0
    length_sum: int = 0
    per_reference: Counter = field(default_factory=Counter)
    sample: list[str] = field(default_factory=list)
    stopped: str = ""
    estimated: int = 0

    def add(self, flag: int, mapq: int, length: int, reference: str) -> None:
        self.reads += 1
        self.length_sum += length
        if flag & FLAG_PAIRED:
            self.paired += 1
        if flag & FLAG_DUPLICATE:
            self.duplicate += 1
        if flag & FLAG_QCFAIL:
            self.qcfail += 1
        if flag & FLAG_UNMAPPED:
            self.unmapped += 1
            return
        if flag & FLAG_SECONDARY:
            self.secondary += 1
        elif flag & FLAG_SUPPLEMENTARY:
            self.supplementary += 1
        else:
            self.mapped_primary += 1
            self.mapq_sum += mapq
            self.per_reference[reference] += 1


# --------------------------------------------------------------------------- #
# Header text
# --------------------------------------------------------------------------- #

def _fields(line: str) -> dict[str, str]:
    values = {}
    for item in line.split("\t")[1:]:
        if ":" in item:
            key, value = item.split(":", 1)
            values.setdefault(key, value)
    return values


def header_lines(header: AlignmentHeader) -> list[str]:
    hd, groups, programs, comments, sq = {}, [], [], 0, []
    for line in header.text.splitlines():
        if line.startswith("@HD"):
            hd = _fields(line)
        elif line.startswith("@RG"):
            groups.append(_fields(line))
        elif line.startswith("@PG"):
            programs.append(_fields(line))
        elif line.startswith("@CO"):
            comments += 1
        elif line.startswith("@SQ"):
            values = _fields(line)
            try:
                sq.append((values.get("SN", "?"), int(values.get("LN", "0"))))
            except ValueError:
                sq.append((values.get("SN", "?"), 0))
    references = header.references or sq
    out = []
    if hd:
        out.append(f"Header: format version {hd.get('VN', '?')}, sort order {hd.get('SO', 'unknown')}"
                   + (f", grouping {hd['GO']}" if hd.get("GO") else ""))
    if references:
        total = sum(length for _, length in references)
        shown = ", ".join(f"{name} ({length:,})" for name, length in references[:SHOWN_REFERENCES])
        more = f", ... {len(references) - SHOWN_REFERENCES} more" if len(references) > SHOWN_REFERENCES else ""
        out.append(f"References: {len(references):,}, total {total:,} bp: {shown}{more}")
    else:
        out.append("References: none in the header (unaligned reads)")
    if groups:
        listed = []
        for group in groups[:10]:
            parts = [group.get("ID", "?")]
            parts += [f"{key}={group[key]}" for key in ("SM", "PL", "LB", "PU", "CN") if group.get(key)]
            listed.append(" ".join(parts))
        out.append(f"Read groups ({len(groups)}): " + "; ".join(listed) + (" ..." if len(groups) > 10 else ""))
    if programs:
        listed = [" ".join(x for x in (p.get("PN") or p.get("ID", "?"), p.get("VN", "")) if x) for p in programs[:10]]
        out.append(f"Programs ({len(programs)}): " + "; ".join(listed))
    if comments:
        out.append(f"Comment lines: {comments}")
    return out


# --------------------------------------------------------------------------- #
# SAM
# --------------------------------------------------------------------------- #

def read_sam(path: Path, budget: Budget) -> tuple[AlignmentHeader, ReadStats]:
    header, stats, text = AlignmentHeader(), ReadStats(), []
    kept = 0                                          # header characters kept (a running total, not a re-sum)
    with BoundedReader(path) as reader:
        for raw in reader.lines():
            line = decode(raw)
            if line.startswith("@"):
                if kept < MAX_HEADER_BYTES:
                    text.append(line)
                    kept += len(line)
                continue
            fields = line.split("\t")
            if len(fields) < 11:
                continue
            try:
                flag, mapq = int(fields[1]), int(fields[4])
            except ValueError:
                continue
            length = len(fields[9]) if fields[9] != "*" else 0
            stats.add(flag, mapq, length, fields[2])
            if len(stats.sample) < SHOWN_READS:
                stats.sample.append("\t".join(fields[:9]) + f"\t<{length} bases>")
            if budget.spent(reader.read_bytes, stats.reads):
                break
        stats.stopped = budget.stopped
        stats.estimated = reader.estimate(stats.reads) if budget.stopped else stats.reads
    header.text = "\n".join(text)
    return header, stats


# --------------------------------------------------------------------------- #
# BAM
# --------------------------------------------------------------------------- #

def _exact(reader: BoundedReader, size: int) -> bytes:
    data = reader.read(size)
    if len(data) != size:
        raise ScienceError("the BAM file ends inside a record (truncated)")
    return data


def read_bam(path: Path, budget: Budget) -> tuple[AlignmentHeader, ReadStats]:
    header, stats = AlignmentHeader(), ReadStats()
    with BoundedReader(path) as reader:
        if reader.codec != "gzip" or reader.read(4) != b"BAM\x01":
            raise ScienceError("not a BAM file (BGZF holding BAM\\1 expected)")
        (l_text,) = struct.unpack("<i", _exact(reader, 4))
        if not 0 <= l_text <= MAX_HEADER_BYTES:
            raise ScienceError(f"BAM header of {l_text} bytes refused")
        header.text = decode(_exact(reader, l_text)).rstrip("\x00")
        (n_ref,) = struct.unpack("<i", _exact(reader, 4))
        if not 0 <= n_ref <= MAX_REFERENCES:
            raise ScienceError(f"BAM with {n_ref} references refused")
        for _ in range(n_ref):
            (l_name,) = struct.unpack("<i", _exact(reader, 4))
            if not 0 < l_name <= 4096:
                raise ScienceError("malformed BAM reference name")
            name = decode(_exact(reader, l_name)).rstrip("\x00")
            (length,) = struct.unpack("<i", _exact(reader, 4))
            header.references.append((name, length))
        names = [name for name, _ in header.references]
        while True:
            size_bytes = reader.read(4)
            if len(size_bytes) < 4:
                break
            (block_size,) = struct.unpack("<i", size_bytes)
            if not 32 <= block_size <= 64 * 1024 * 1024:
                raise ScienceError(f"malformed BAM record of {block_size} bytes")
            record = _exact(reader, block_size)
            ref_id, pos, l_name, mapq, _bin, n_cigar, flag, l_seq = struct.unpack_from("<iiBBHHHi", record, 0)
            reference = names[ref_id] if 0 <= ref_id < len(names) else "*"
            stats.add(flag, mapq, l_seq, reference)
            if len(stats.sample) < SHOWN_READS:
                stats.sample.append(_bam_sam_line(record, names, ref_id, pos, l_name, mapq, n_cigar, flag, l_seq))
            if budget.spent(reader.read_bytes, stats.reads):
                break
        stats.stopped = budget.stopped
        stats.estimated = reader.estimate(stats.reads) if budget.stopped else stats.reads
    return header, stats


def _bam_sam_line(record: bytes, names: list[str], ref_id: int, pos: int, l_name: int, mapq: int, n_cigar: int,
                  flag: int, l_seq: int) -> str:
    next_ref, next_pos, tlen = struct.unpack_from("<iii", record, 20)
    offset = 32
    name = decode(record[offset:offset + l_name]).rstrip("\x00")
    offset += l_name
    cigar = ""
    if 4 * n_cigar <= len(record) - offset:
        ops = struct.unpack_from(f"<{n_cigar}I", record, offset)
        cigar = "".join(f"{op >> 4}{CIGAR_OPS[op & 0xF] if (op & 0xF) < len(CIGAR_OPS) else '?'}" for op in ops)
    rname = names[ref_id] if 0 <= ref_id < len(names) else "*"
    rnext = "=" if next_ref == ref_id and next_ref >= 0 else (names[next_ref] if 0 <= next_ref < len(names) else "*")
    return f"{name}\t{flag}\t{rname}\t{pos + 1}\t{mapq}\t{cigar or '*'}\t{rnext}\t{next_pos + 1}\t{tlen}\t<{l_seq} bases>"


# --------------------------------------------------------------------------- #
# CRAM
# --------------------------------------------------------------------------- #

class _Cursor:
    def __init__(self, data: bytes):
        self.data, self.at = data, 0

    def take(self, size: int) -> bytes:
        if self.at + size > len(self.data):
            raise ScienceError("the CRAM container header is truncated")
        piece = self.data[self.at:self.at + size]
        self.at += size
        return piece

    def byte(self) -> int:
        return self.take(1)[0]

    def varint(self, ltf8: bool = False) -> int:
        """ITF8 (up to 5 bytes) / LTF8 (up to 9 bytes): the leading 1 bits of the first byte say how many follow."""
        first = self.byte()
        extra = 0
        while extra < 8 and first & (0x80 >> extra):
            extra += 1
        if not ltf8 and extra >= 4:
            rest = self.take(4)
            return ((first & 0x0F) << 28) | (rest[0] << 20) | (rest[1] << 12) | (rest[2] << 4) | (rest[3] & 0x0F)
        value = first & (0xFF >> (extra + 1)) if extra < 8 else 0
        for byte in self.take(extra):
            value = (value << 8) | byte
        if not ltf8 and value & 0x80000000:
            value -= 1 << 32
        return value


def read_cram_header(path: Path) -> tuple[str, AlignmentHeader]:
    with open(path, "rb") as handle:
        head = handle.read(26)
        if len(head) < 26 or head[:4] != b"CRAM":
            raise ScienceError("not a CRAM file")
        major, minor = head[4], head[5]
        version = f"{major}.{minor}"
        (length,) = struct.unpack("<i", handle.read(4))
        cursor = _Cursor(handle.read(256))
        for _ in range(3):
            cursor.varint()                          # reference id, start, span
        cursor.varint()                              # records
        cursor.varint(major >= 3)                    # record counter (LTF8 from CRAM 3)
        cursor.varint(major >= 3)                    # bases
        cursor.varint()                              # blocks
        for _ in range(max(0, min(cursor.varint(), 10_000))):
            cursor.varint()                          # landmarks
        if major >= 3:
            cursor.take(4)                           # CRC32
        handle.seek(26 + 4 + cursor.at)
        if not 0 < length <= MAX_HEADER_BYTES + 1024:
            raise ScienceError(f"CRAM header container of {length} bytes refused")
        block = _Cursor(handle.read(length))
        method, content_type = block.byte(), block.byte()
        block.varint()                               # content id
        compressed, raw_size = block.varint(), block.varint()
        if content_type != 0 or not 0 <= raw_size <= MAX_HEADER_BYTES or compressed < 0:
            raise ScienceError("the first CRAM block is not a file header")
        data = block.take(compressed)
        limit = MAX_HEADER_BYTES + 1                     # the output is capped: the declared raw size can lie
        try:
            if method == 1:
                data = zlib.decompressobj(wbits=47).decompress(data, limit)      # gzip or zlib framing
            elif method == 2:
                data = bz2.BZ2Decompressor().decompress(data, limit)
            elif method == 3:
                data = lzma.LZMADecompressor().decompress(data, limit)
            elif method != 0:
                raise ScienceError(f"CRAM header compressed with method {method} (not read here)")
        except (OSError, EOFError, lzma.LZMAError, zlib.error, ValueError) as exc:
            raise ScienceError(f"CRAM header not decompressed: {exc}") from exc
        if len(data) > MAX_HEADER_BYTES:
            raise ScienceError(f"CRAM header expanding beyond {MAX_HEADER_BYTES // 2**20} MB refused")
        if len(data) < 4:
            raise ScienceError("the CRAM header block is empty")
        (text_length,) = struct.unpack_from("<i", data, 0)
        text = decode(data[4:4 + max(0, min(text_length, len(data) - 4))]).rstrip("\x00")
    return version, AlignmentHeader(text=text)


def _cram_reads(path: Path, budget: Budget) -> ReadStats | None:
    try:
        import pysam  # type: ignore
    except ImportError:
        return None
    stats = ReadStats()
    try:
        with pysam.AlignmentFile(str(path), "rc", check_sq=False) as cram:
            for read in cram.fetch(until_eof=True):
                stats.add(read.flag, read.mapping_quality, read.query_length or 0, read.reference_name or "*")
                if len(stats.sample) < SHOWN_READS:
                    stats.sample.append("\t".join(read.to_string().split("\t")[:9]))
                if budget.spent(0, stats.reads):
                    break
    except (OSError, ValueError) as exc:
        stats.sample.append(f"(reads not decoded: {exc})")
    stats.stopped = budget.stopped
    return stats


# --------------------------------------------------------------------------- #
# Description
# --------------------------------------------------------------------------- #

def read_stats_lines(stats: ReadStats) -> list[str]:
    if not stats.reads:
        return ["Reads: none"]
    reads = f"{stats.reads:,}"
    if stats.stopped:
        reads += f" scanned ({stats.stopped}" + (f"; whole file ~{stats.estimated:,}" if stats.estimated else "") + ")"
    pct = lambda n: f"{100 * n / stats.reads:.1f}%"           # noqa: E731
    out = [f"Reads: {reads}; mapped {pct(stats.reads - stats.unmapped)}, unmapped {pct(stats.unmapped)}, "
           f"secondary {stats.secondary:,}, supplementary {stats.supplementary:,}, duplicates {pct(stats.duplicate)}, "
           f"paired {pct(stats.paired)}" + (f", QC-failed {stats.qcfail:,}" if stats.qcfail else "")]
    out.append(f"Mean read length {stats.length_sum / stats.reads:.1f}"
               + (f"; mean mapping quality {stats.mapq_sum / stats.mapped_primary:.1f}" if stats.mapped_primary else ""))
    if stats.per_reference:
        top = ", ".join(f"{name} {count:,}" for name, count in stats.per_reference.most_common(8))
        out.append(f"Primary alignments per reference (top): {top}")
    if stats.sample:
        out.append("First reads (QNAME FLAG RNAME POS MAPQ CIGAR RNEXT PNEXT TLEN):\n  " + "\n  ".join(stats.sample))
    return out


def _index_note(path: Path) -> str:
    for suffix in (".bai", ".csi", ".crai"):
        if Path(str(path) + suffix).exists() or path.with_suffix(suffix).exists():
            return f"Index: {suffix} present"
    return "Index: none next to the file"


def describe(path: Path, budget: Budget) -> str:
    suffix = path.suffix.lower()
    size = human_bytes(path.stat().st_size)
    if suffix == ".cram":
        version, header = read_cram_header(path)
        lines = [f"CRAM {version} alignment file {path.name} ({size})"] + header_lines(header)
        stats = _cram_reads(path, budget)
        if stats is None:
            lines.append("Reads: not decoded (CRAM reads need pysam, not installed in the engine's Python; "
                         "samtools view can read them with the reference)")
        else:
            lines += read_stats_lines(stats)
        lines.append(_index_note(path))
        return "\n".join(lines)
    header, stats = read_bam(path, budget) if suffix == ".bam" else read_sam(path, budget)
    kind = "BAM" if suffix == ".bam" else "SAM"
    lines = [f"{kind} alignment file {path.name} ({size})"] + header_lines(header) + read_stats_lines(stats)
    if kind == "BAM":
        lines.append(_index_note(path))
    return "\n".join(lines)


def short_description(path: Path, budget: Budget) -> str:
    suffix = path.suffix.lower()
    if suffix == ".cram":
        version, header = read_cram_header(path)
        references = sum(1 for line in header.text.splitlines() if line.startswith("@SQ"))
        return f"CRAM {version}: {references:,} references"
    budget.max_records = min(budget.max_records, 200_000)
    header, stats = read_bam(path, budget) if suffix == ".bam" else read_sam(path, budget)
    references = len(header.references) or sum(1 for line in header.text.splitlines() if line.startswith("@SQ"))
    kind = "BAM" if suffix == ".bam" else "SAM"
    mapped = f", {100 * (stats.reads - stats.unmapped) / stats.reads:.0f}% mapped" if stats.reads else ""
    count = f"{'~' if stats.stopped else ''}{stats.estimated or stats.reads:,} reads"
    return f"{kind}: {references:,} references, {count}{mapped}"
