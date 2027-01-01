"""
FASTA and FASTQ (plain or compressed): sequence count, total length, min / mean / max, N50, GC and N content, and
for FASTQ the base qualities (mean, Q20 / Q30 fractions, the encoding offset seen).

The scan is bounded (textio.Budget): a huge file is described from the records read, and the totals of the whole
file are given as an estimate from the share of the file consumed. Protein FASTA (letters beyond nucleotides and
IUPAC codes) gets lengths and composition without GC.
"""

from __future__ import annotations

from array import array
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path

import numpy as np

from engine.formats.scientific_files.textio import Budget, BoundedReader, decode, human_bytes

NUCLEOTIDES = b"ACGTUNacgtunRYKMSWBDHVrykmswbdhv-.*"
QUALITY_CHUNK = 8 * 1024 * 1024
SHOWN_NAMES = 3


@dataclass
class SequenceStats:
    fmt: str
    records: int = 0
    lengths: array = field(default_factory=lambda: array("Q"))
    bases: int = 0
    gc: int = 0
    n: int = 0
    other: int = 0                          # letters that are not nucleotides (a protein file), in the sample
    sampled_bases: int = 0                  # letters of the sampled records `other` is measured on
    names: list[str] = field(default_factory=list)
    quality_hist: np.ndarray | None = None
    stopped: str = ""
    estimated_records: int = 0
    malformed: int = 0

    @property
    def protein(self) -> bool:
        # other is sampled, so it is compared with the sampled letters, not all of them (review 2026-10-29)
        return self.sampled_bases > 0 and self.other > 0.1 * self.sampled_bases


def _composition(stats: SequenceStats, sequence: bytes) -> None:
    length = len(sequence)
    stats.bases += length
    upper = sequence.upper()
    stats.gc += upper.count(b"G") + upper.count(b"C") + upper.count(b"S")
    stats.n += upper.count(b"N")
    if stats.records <= 1000 or stats.records % 97 == 0:          # a sample is enough to tell protein from DNA
        stats.other += len(upper.translate(None, NUCLEOTIDES))
        stats.sampled_bases += length


def read_sequences(path: Path, budget: Budget) -> SequenceStats:
    with BoundedReader(path) as reader:
        first = b""
        lines = reader.lines()
        for line in lines:
            if line.strip():
                first = line
                break
        fmt = "fastq" if first.startswith(b"@") else "fasta"
        stats = SequenceStats(fmt)
        if fmt == "fasta":
            _read_fasta(first, lines, stats, reader, budget)
        else:
            _read_fastq(first, lines, stats, reader, budget)
        stats.stopped = budget.stopped
        stats.estimated_records = reader.estimate(stats.records) if budget.stopped else stats.records
    return stats


def _name(header: bytes) -> str:
    words = header[1:].split()
    return decode(words[0] if words else b"")[:80]


def _read_fasta(first: bytes, lines, stats: SequenceStats, reader: BoundedReader, budget: Budget) -> None:
    current: int | None = None                    # length of the record being read
    for line in chain([first], lines):
        if line.startswith(b">"):
            if current is not None:
                stats.lengths.append(current)
                current = None
                if budget.spent(reader.read_bytes, stats.records):
                    break                          # the next record is not read
            stats.records += 1
            current = 0
            if len(stats.names) < SHOWN_NAMES:
                stats.names.append(_name(line))
        elif current is not None and line and not line.startswith(b";"):
            sequence = line.strip()
            current += len(sequence)
            _composition(stats, sequence)
    if current is not None:
        stats.lengths.append(current)


def _read_fastq(first: bytes, lines, stats: SequenceStats, reader: BoundedReader, budget: Budget) -> None:
    hist = np.zeros(256, dtype=np.int64)
    pending: list[bytes] = []
    pending_size = 0
    header = first
    while header is not None:
        if not header.startswith(b"@"):
            stats.malformed += 1
            header = next(lines, None)
            continue
        sequence = next(lines, None)
        plus = next(lines, None)
        quality = next(lines, None)
        if sequence is None or plus is None or quality is None or not plus.startswith(b"+"):
            stats.malformed += 1
            break
        stats.records += 1
        if len(stats.names) < SHOWN_NAMES:
            stats.names.append(_name(header))
        stats.lengths.append(len(sequence))
        _composition(stats, sequence)
        if len(quality) != len(sequence):
            stats.malformed += 1
        pending.append(quality)
        pending_size += len(quality)
        if pending_size >= QUALITY_CHUNK:
            hist += np.bincount(np.frombuffer(b"".join(pending), dtype=np.uint8), minlength=256)
            pending, pending_size = [], 0
        if budget.spent(reader.read_bytes, stats.records):
            break
        header = next(lines, None)
        while header is not None and not header.strip():
            header = next(lines, None)
    if pending:
        hist += np.bincount(np.frombuffer(b"".join(pending), dtype=np.uint8), minlength=256)
    stats.quality_hist = hist


def n50(lengths) -> int:
    if not len(lengths):
        return 0
    ordered = np.sort(np.frombuffer(lengths, dtype=np.uint64))[::-1]
    half = ordered.sum() / 2
    return int(ordered[np.searchsorted(np.cumsum(ordered), half)])


def quality_summary(hist: np.ndarray) -> dict:
    total = int(hist.sum())
    if not total:
        return {}
    codes = np.nonzero(hist)[0]
    low, high = int(codes.min()), int(codes.max())
    offset = 64 if low >= 64 and high > 75 else 33          # Phred+64 (old Illumina) only when no lower code is seen
    scores = np.arange(256) - offset
    mean = float((hist * scores).sum() / total)
    q20 = float(hist[offset + 20:].sum() / total)
    q30 = float(hist[offset + 30:].sum() / total)
    return {"offset": offset, "mean": mean, "q20": q20, "q30": q30, "min": low - offset, "max": high - offset}


def describe(path: Path, budget: Budget) -> str:
    stats = read_sequences(path, budget)
    kind = "FASTQ" if stats.fmt == "fastq" else "FASTA"
    lines = [f"{kind} file {path.name} ({human_bytes(path.stat().st_size)})"]
    if not stats.records:
        return lines[0] + ": no sequence records found."
    lengths = np.frombuffer(stats.lengths, dtype=np.uint64) if len(stats.lengths) else np.zeros(1, dtype=np.uint64)
    count = f"{stats.records:,} sequences"
    if stats.stopped:
        count += f" read ({stats.stopped}; whole file estimated ~{stats.estimated_records:,})"
    lines.append(f"{'Reads' if kind == 'FASTQ' else 'Sequences'}: {count}")
    alphabet = "protein" if stats.protein else "nucleotide"
    lines.append(f"Alphabet: {alphabet}; total length {stats.bases:,} {'residues' if stats.protein else 'bp'}")
    lines.append(f"Length: min {int(lengths.min()):,}, mean {float(lengths.mean()):,.1f}, max {int(lengths.max()):,}, "
                 f"N50 {n50(stats.lengths):,}")
    if not stats.protein and stats.bases:
        acgt = max(1, stats.bases - stats.n)
        lines.append(f"GC content {100 * stats.gc / acgt:.2f}% (of non-N bases); N {100 * stats.n / stats.bases:.3f}%")
    if stats.quality_hist is not None:
        quality = quality_summary(stats.quality_hist)
        if quality:
            lines.append(f"Base quality (Phred+{quality['offset']}): mean {quality['mean']:.1f}, range "
                         f"{quality['min']}-{quality['max']}, >=Q20 {100 * quality['q20']:.1f}%, "
                         f">=Q30 {100 * quality['q30']:.1f}%")
    if stats.malformed:
        lines.append(f"Malformed records: {stats.malformed:,}")
    if stats.names:
        lines.append("First names: " + ", ".join(stats.names))
    return "\n".join(lines)


def short_description(path: Path, budget: Budget) -> str:
    stats = read_sequences(path, budget)
    kind = "FASTQ" if stats.fmt == "fastq" else "FASTA"
    if not stats.records:
        return f"{kind}: no records"
    count = f"~{stats.estimated_records:,}" if stats.stopped else f"{stats.records:,}"
    text = f"{kind}: {count} {'reads' if kind == 'FASTQ' else 'sequences'}, N50 {n50(stats.lengths):,}"
    if not stats.protein and stats.bases:
        text += f", GC {100 * stats.gc / max(1, stats.bases - stats.n):.1f}%"
    elif stats.protein:
        text += ", protein"
    return text
