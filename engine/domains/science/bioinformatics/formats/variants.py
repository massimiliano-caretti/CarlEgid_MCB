"""
VCF (plain or bgzip) and BCF 2.x (BGZF): the header (file format, reference, source, contigs, INFO / FORMAT / FILTER
fields, samples) and a bounded scan of the records: variants by type (SNV, MNV, insertion, deletion, complex,
structural / symbolic), multi-allelic sites, PASS share, transitions / transversions of the SNVs, records per
chromosome.

BCF records are parsed from their binary layout (l_shared, l_indiv, the shared part: CHROM, POS, rlen, QUAL,
n_allele / n_info, ID and the alleles as typed strings, FILTER as a typed int vector); the per-sample part is skipped.
"""

from __future__ import annotations

import re
import struct
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.scientific_files import ScienceError
from engine.formats.scientific_files.textio import Budget, BoundedReader, decode, human_bytes

MAX_HEADER_BYTES = 64 * 1024 * 1024
SHOWN_SAMPLES = 20
SHOWN_FIELDS = 40
TRANSITIONS = {("A", "G"), ("G", "A"), ("C", "T"), ("T", "C")}


@dataclass
class VariantScan:
    header: list[str] = field(default_factory=list)
    samples: list[str] = field(default_factory=list)
    records: int = 0
    types: Counter = field(default_factory=Counter)
    chromosomes: Counter = field(default_factory=Counter)
    multiallelic: int = 0
    passed: int = 0
    transitions: int = 0
    transversions: int = 0
    stopped: str = ""
    estimated: int = 0

    def add(self, chrom: str, ref: str, alts: list[str], passed: bool) -> None:
        self.records += 1
        self.chromosomes[chrom] += 1
        if passed:
            self.passed += 1
        alts = [a for a in alts if a not in (".", "*", "")]
        if len(alts) > 1:
            self.multiallelic += 1
        for alt in alts:
            kind = variant_type(ref, alt)
            self.types[kind] += 1
            if kind == "SNV":
                if (ref.upper(), alt.upper()) in TRANSITIONS:
                    self.transitions += 1
                else:
                    self.transversions += 1


def variant_type(ref: str, alt: str) -> str:
    if alt.startswith("<") or "[" in alt or "]" in alt:
        return "structural / symbolic"
    if len(ref) == len(alt) == 1:
        return "SNV"
    if len(ref) == len(alt):
        return "MNV"
    if len(ref) < len(alt) and alt.upper().startswith(ref.upper()):
        return "insertion"
    if len(ref) > len(alt) and ref.upper().startswith(alt.upper()):
        return "deletion"
    return "complex indel"


def _meta(lines: list[str], key: str) -> list[dict[str, str]]:
    found = []
    for line in lines:
        if line.startswith(f"##{key}=<") and line.endswith(">"):
            body = line[len(key) + 4:-1]
            values = dict(re.findall(r'(\w+)=("(?:[^"\\]|\\.)*"|[^,]*)', body))
            found.append({k: v.strip('"') for k, v in values.items()})
    return found


def read_vcf(path: Path, budget: Budget) -> VariantScan:
    scan = VariantScan()
    with BoundedReader(path) as reader:
        size = 0
        for raw in reader.lines():
            if raw.startswith(b"##"):
                size += len(raw)
                if size < MAX_HEADER_BYTES:
                    scan.header.append(decode(raw))
                continue
            if raw.startswith(b"#CHROM"):
                scan.samples = decode(raw).split("\t")[9:]
                continue
            fields = raw.split(b"\t", 7)
            if len(fields) < 7:
                continue
            scan.add(decode(fields[0]), decode(fields[3]), decode(fields[4]).split(","), fields[6] in (b"PASS",))
            if budget.spent(reader.read_bytes, scan.records):
                break
        scan.stopped = budget.stopped
        scan.estimated = reader.estimate(scan.records) if budget.stopped else scan.records
    return scan


def _typed(data: bytes, at: int) -> tuple[int, int, int]:
    """(type, count, offset after the descriptor) of a BCF typed value."""
    descriptor = data[at]
    kind, count = descriptor & 0x0F, descriptor >> 4
    at += 1
    if count == 15:
        size_kind = data[at] & 0x0F
        at += 1
        width = {1: 1, 2: 2, 3: 4}.get(size_kind)
        if width is None:
            raise ScienceError("malformed BCF typed value")
        count = int.from_bytes(data[at:at + width], "little", signed=True)
        at += width
    return kind, count, at


def _typed_string(data: bytes, at: int) -> tuple[str, int]:
    kind, count, at = _typed(data, at)
    if kind != 7 and count:
        raise ScienceError("BCF string expected")
    return decode(data[at:at + count]).rstrip("\x00"), at + count


def read_bcf(path: Path, budget: Budget) -> VariantScan:
    scan = VariantScan()
    with BoundedReader(path) as reader:
        magic = reader.read(5)
        if magic[:3] != b"BCF" or magic[3] != 2:
            raise ScienceError("not a BCF 2 file")
        (l_text,) = struct.unpack("<I", reader.read(4))
        if l_text > MAX_HEADER_BYTES:
            raise ScienceError(f"BCF header of {l_text} bytes refused")
        text = decode(reader.read(l_text)).rstrip("\x00")
        contigs: list[str] = []
        for line in text.splitlines():
            if line.startswith("##"):
                scan.header.append(line)
            elif line.startswith("#CHROM"):
                scan.samples = line.split("\t")[9:]
        indexed = {}
        for number, contig in enumerate(_meta(scan.header, "contig")):
            index = int(contig["IDX"]) if contig.get("IDX", "").isdigit() else number
            indexed[index] = contig.get("ID", "?")
        contigs = [indexed.get(i, "?") for i in range(max(indexed) + 1)] if indexed else []
        while True:
            lengths = reader.read(8)
            if len(lengths) < 8:
                break
            l_shared, l_indiv = struct.unpack("<II", lengths)
            if l_shared < 24 or l_shared > 256 * 1024 * 1024 or l_indiv > 1024 * 1024 * 1024:
                raise ScienceError("malformed BCF record")
            shared = reader.read(l_shared)
            if len(shared) < l_shared:
                raise ScienceError("the BCF file ends inside a record (truncated)")
            remaining = l_indiv
            while remaining > 0:                     # the per-sample part is skipped in bounded pieces
                piece = reader.read(min(remaining, 4 * 1024 * 1024))
                if not piece:
                    raise ScienceError("the BCF file ends inside a record (truncated)")
                remaining -= len(piece)
            chrom, _pos, _rlen = struct.unpack_from("<iii", shared, 0)
            n_allele = struct.unpack_from("<I", shared, 16)[0] >> 16
            at = 24
            _id, at = _typed_string(shared, at)
            alleles = []
            for _ in range(min(n_allele, 10_000)):
                allele, at = _typed_string(shared, at)
                alleles.append(allele)
            kind, count, at = _typed(shared, at)
            width = {1: 1, 2: 2, 3: 4}.get(kind)            # the FILTER vector is int8, int16 or int32
            filters = ([int.from_bytes(shared[at + k * width:at + (k + 1) * width], "little", signed=True)
                        for k in range(max(0, count))] if width else [])
            name = contigs[chrom] if 0 <= chrom < len(contigs) else str(chrom)
            scan.add(name, alleles[0] if alleles else "", alleles[1:], filters == [0])
            if budget.spent(reader.read_bytes, scan.records):
                break
        scan.stopped = budget.stopped
        scan.estimated = reader.estimate(scan.records) if budget.stopped else scan.records
    return scan


def read_variants(path: Path, budget: Budget) -> VariantScan:
    return read_bcf(path, budget) if path.name.lower().endswith(".bcf") else read_vcf(path, budget)


def _field_list(entries: list[dict[str, str]]) -> str:
    shown = [f"{e.get('ID', '?')} ({e.get('Number', '?')}, {e.get('Type', '?')})" for e in entries[:SHOWN_FIELDS]]
    return ", ".join(shown) + (f", ... {len(entries) - SHOWN_FIELDS} more" if len(entries) > SHOWN_FIELDS else "")


def describe(path: Path, budget: Budget) -> str:
    scan = read_variants(path, budget)
    kind = "BCF" if path.name.lower().endswith(".bcf") else "VCF"
    version = next((line.split("=", 1)[1] for line in scan.header if line.startswith("##fileformat=")), "?")
    lines = [f"{kind} file {path.name} ({human_bytes(path.stat().st_size)}), format {version}"]
    for key in ("reference", "source"):
        value = next((line.split("=", 1)[1] for line in scan.header if line.startswith(f"##{key}=")), "")
        if value:
            lines.append(f"{key.capitalize()}: {value[:200]}")
    contigs = _meta(scan.header, "contig")
    if contigs:
        shown = ", ".join(c.get("ID", "?") + (f" ({int(c['length']):,})" if c.get("length", "").isdigit() else "")
                          for c in contigs[:25])
        lines.append(f"Contigs in the header: {len(contigs):,}: {shown}" + (" ..." if len(contigs) > 25 else ""))
    samples = scan.samples
    lines.append(f"Samples: {len(samples):,}" + (": " + ", ".join(samples[:SHOWN_SAMPLES]) if samples else " (sites only)")
                 + (" ..." if len(samples) > SHOWN_SAMPLES else ""))
    for key in ("INFO", "FORMAT"):
        entries = _meta(scan.header, key)
        if entries:
            lines.append(f"{key} fields ({len(entries)}): {_field_list(entries)}")
    filters = _meta(scan.header, "FILTER")
    if filters:
        lines.append("FILTER values: " + ", ".join(f.get("ID", "?") for f in filters[:30]))
    records = f"{scan.records:,}"
    if scan.stopped:
        records += f" scanned ({scan.stopped}; whole file ~{scan.estimated:,})"
    lines.append(f"Records: {records}")
    if scan.records:
        lines.append("Alleles by type: " + ", ".join(f"{k} {v:,}" for k, v in scan.types.most_common()))
        lines.append(f"Multi-allelic sites {scan.multiallelic:,}; FILTER PASS {100 * scan.passed / scan.records:.1f}%")
        if scan.transversions:
            lines.append(f"SNV transitions / transversions (Ti/Tv): {scan.transitions / scan.transversions:.2f}")
        lines.append("Records per chromosome (top): "
                     + ", ".join(f"{name} {count:,}" for name, count in scan.chromosomes.most_common(12)))
    return "\n".join(lines)


def short_description(path: Path, budget: Budget) -> str:
    budget.max_records = min(budget.max_records, 200_000)
    scan = read_variants(path, budget)
    kind = "BCF" if path.name.lower().endswith(".bcf") else "VCF"
    count = f"~{scan.estimated:,}" if scan.stopped else f"{scan.records:,}"
    top = ", ".join(f"{k} {v:,}" for k, v in scan.types.most_common(3))
    return f"{kind}: {len(scan.samples):,} samples, {count} variants" + (f" ({top})" if top and not scan.stopped else "")
