"""
Genomic feature files (plain or compressed): BED (3-12 columns; track / browser lines), GFF3 and GTF (9 columns).
A bounded scan counts features by type (GFF / GTF column 3; for BED the column count says which BED it is) and per
chromosome, with the total span, the strands and, for GTF / GFF, the genes and transcripts named in the attributes.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.scientific_files.textio import Budget, BoundedReader, decode, human_bytes

MAX_IDS = 2_000_000                         # gene / transcript ids remembered for the distinct counts


@dataclass
class FeatureScan:
    kind: str
    features: int = 0
    types: Counter = field(default_factory=Counter)
    chromosomes: Counter = field(default_factory=Counter)
    strands: Counter = field(default_factory=Counter)
    bases: int = 0
    columns: Counter = field(default_factory=Counter)
    genes: set = field(default_factory=set)
    transcripts: set = field(default_factory=set)
    sources: Counter = field(default_factory=Counter)
    directives: list[str] = field(default_factory=list)
    malformed: int = 0
    stopped: str = ""
    estimated: int = 0


GTF_ID = re.compile(r'(gene_id|transcript_id)\s+"([^"]*)"')
GFF_ID = re.compile(r"(?:^|;)\s*(ID|Parent|gene_id|transcript_id)=([^;]*)")


def feature_kind(path: Path) -> str:
    name = path.name.lower()
    for codec in (".gz", ".bgz", ".bz2", ".xz"):
        if name.endswith(codec):
            name = name[:-len(codec)]
    return {".gtf": "GTF", ".gff": "GFF", ".gff3": "GFF3"}.get(Path(name).suffix, "BED")


def read_features(path: Path, budget: Budget) -> FeatureScan:
    scan = FeatureScan(feature_kind(path))
    gff = scan.kind != "BED"
    with BoundedReader(path) as reader:
        for raw in reader.lines():
            if not raw.strip():
                continue
            if raw.startswith(b"#"):
                if raw.startswith(b"##") and len(scan.directives) < 10:
                    scan.directives.append(decode(raw)[:200])
                if raw.startswith(b"##FASTA"):
                    break                                       # GFF3 with sequences appended: features end here
                continue
            if raw.startswith((b"track", b"browser")):
                continue
            fields = raw.split(b"\t")
            try:
                if gff:
                    if len(fields) < 9:
                        raise ValueError
                    start, end = int(fields[3]), int(fields[4])
                    scan.types[decode(fields[2])] += 1
                    scan.sources[decode(fields[1])] += 1
                    strand = decode(fields[6])
                    attributes = decode(fields[8])
                    pattern = GTF_ID if scan.kind == "GTF" else GFF_ID
                    if len(scan.genes) + len(scan.transcripts) < MAX_IDS:
                        for key, value in pattern.findall(attributes):
                            if key == "gene_id" or (key == "ID" and decode(fields[2]) == "gene"):
                                scan.genes.add(value)
                            elif key == "transcript_id" or (key == "ID" and decode(fields[2]) in ("mRNA", "transcript")):
                                scan.transcripts.add(value)
                    span = end - start + 1
                else:
                    if len(fields) < 3:
                        fields = raw.split()
                    start, end = int(fields[1]), int(fields[2])
                    scan.columns[len(fields)] += 1
                    strand = decode(fields[5]) if len(fields) > 5 else "."
                    span = end - start
            except (ValueError, IndexError):
                scan.malformed += 1
                continue
            scan.features += 1
            scan.chromosomes[decode(fields[0])] += 1
            scan.strands[strand] += 1
            scan.bases += max(0, span)
            if budget.spent(reader.read_bytes, scan.features):
                break
        scan.stopped = budget.stopped
        scan.estimated = reader.estimate(scan.features) if budget.stopped else scan.features
    return scan


def describe(path: Path, budget: Budget) -> str:
    scan = read_features(path, budget)
    lines = [f"{scan.kind} feature file {path.name} ({human_bytes(path.stat().st_size)})"]
    features = f"{scan.features:,}"
    if scan.stopped:
        features += f" read ({scan.stopped}; whole file ~{scan.estimated:,})"
    lines.append(f"Features: {features}; total span {scan.bases:,} bp")
    if scan.types:
        lines.append("By type: " + ", ".join(f"{k} {v:,}" for k, v in scan.types.most_common(15)))
    if scan.columns:
        common = scan.columns.most_common(1)[0][0]
        lines.append(f"BED columns: {common} (BED{common})")
    if scan.genes or scan.transcripts:
        lines.append(f"Distinct genes {len(scan.genes):,}, transcripts {len(scan.transcripts):,}")
    if scan.sources:
        lines.append("Sources: " + ", ".join(f"{k} {v:,}" for k, v in scan.sources.most_common(5)))
    lines.append(f"Chromosomes / sequences: {len(scan.chromosomes):,}: "
                 + ", ".join(f"{k} {v:,}" for k, v in scan.chromosomes.most_common(15))
                 + (" ..." if len(scan.chromosomes) > 15 else ""))
    if scan.strands:
        lines.append("Strands: " + ", ".join(f"{k} {v:,}" for k, v in scan.strands.most_common()))
    if scan.directives:
        lines.append("Directives: " + "; ".join(scan.directives[:5]))
    if scan.malformed:
        lines.append(f"Lines not read (malformed): {scan.malformed:,}")
    return "\n".join(lines)


def short_description(path: Path, budget: Budget) -> str:
    budget.max_records = min(budget.max_records, 500_000)
    scan = read_features(path, budget)
    count = f"~{scan.estimated:,}" if scan.stopped else f"{scan.features:,}"
    text = f"{scan.kind}: {count} features on {len(scan.chromosomes):,} sequences"
    if scan.types:
        text += " (" + ", ".join(f"{k} {v:,}" for k, v in scan.types.most_common(3)) + ")"
    return text
