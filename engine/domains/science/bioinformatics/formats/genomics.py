"""
Readers of the genomics formats the Bioinformatics agent declares beyond sequences / alignments / variants /
features, in pure Python (no pyBigWig, no UCSC tools): every number is read from the file, bounded by the scan Budget.

  bigWig / bigBed  (.bw .bigwig / .bb .bigbed)  the 64-byte header, the chromosome B+ tree (names and sizes), the
                   total summary (bases covered, min / max / mean / standard deviation of a bigWig), a bigBed's item
                   count and autoSql schema, the zoom levels (UCSC BBI format, Kent et al. 2010)
  .2bit            the sequences' names and lengths, N blocks and soft-masked (lower-case) bases per sequence
  bedGraph / WIG   (.bedgraph .bdg / .wig)  intervals, chromosomes, bases covered, value range and length-weighted mean
  GFA              (.gfa, v1 and v2)  segments, links / edges, paths / walks, total length, N50, GC when sequences are in
  BLAST tabular    (-outfmt 6 / 7; .m8 .b6 .blast6 .outfmt6 .blast*, and .tsv / .txt with exactly that layout)
                   hits, queries with hits, subjects, identity, best e-value and bit score per query
  HMMER            profile files .hmm (models with NAME / ACC / LENG / ALPH) and the --tblout / --domtblout tables
  MultiQC          multiqc_data.json: version, modules, samples and the range of each general-statistics metric
"""

from __future__ import annotations

import json
import re
import statistics
import struct
from collections import Counter
from pathlib import Path

from engine.formats.scientific_files import ScienceError
from engine.formats.scientific_files.textio import Budget, BoundedReader, decode, human_bytes
from engine.formats.common.budget import check_size

BIGWIG_MAGIC = 0x888FFC26
BIGBED_MAGIC = 0x8789F2EB
CHROM_TREE_MAGIC = 0x78CA8C91
TWOBIT_MAGIC = 0x1A412743
MAX_CHROMS = 100_000                         # chromosome entries read from a B+ tree
MAX_TWOBIT_SEQS = 200_000
MAX_JSON_BYTES = 200 * 1024 * 1024
LISTED = 15

BBI_SUFFIXES = (".bw", ".bigwig", ".bb", ".bigbed")
TEXT_SUFFIXES = (".bedgraph", ".bdg", ".wig", ".gfa")
BLAST_SUFFIXES = (".m8", ".b6", ".blast6", ".outfmt6", ".blast", ".blastn", ".blastp", ".blastx", ".tblastn",
                  ".tblastx")
HMMER_TABLE_SUFFIXES = (".tbl", ".tblout", ".domtbl", ".domtblout")


# --------------------------------------------------------------------------- #
# Detection (called by engine/formats/scientific_files/detect.py with the first decompressed KB)
# --------------------------------------------------------------------------- #

def _blast_row(fields: list[str]) -> bool:
    if len(fields) != 12:
        return False
    try:
        identity = float(fields[2])
        [int(f) for f in fields[3:10]]
        float(fields[10])
        float(fields[11])
    except ValueError:
        return False
    return 0 <= identity <= 100 and bool(fields[0]) and bool(fields[1])


def is_blast_tabular(head: str) -> bool:
    rows = [line.split("\t") for line in head.splitlines()[:40] if line.strip() and not line.startswith("#")]
    rows = rows[:-1] if len(rows) > 1 else rows                  # the last line of the head may be cut
    return bool(rows) and all(_blast_row(r) for r in rows[:10])


def kind_of(path: Path, suffix: str, head: bytes) -> str | None:
    """The genomics format of a file (see the module docstring), or None."""
    name = path.name.lower()
    if suffix in BBI_SUFFIXES and len(head) >= 4:
        magic = struct.unpack("<I", head[:4])[0]
        if magic in (BIGWIG_MAGIC, BIGBED_MAGIC) or struct.unpack(">I", head[:4])[0] in (BIGWIG_MAGIC, BIGBED_MAGIC):
            return "bbi"
        return None
    if suffix == ".2bit" and len(head) >= 4:
        return "twobit" if TWOBIT_MAGIC in struct.unpack("<I", head[:4]) + struct.unpack(">I", head[:4]) else None
    text = head.decode("latin-1", errors="replace")
    if suffix in (".bedgraph", ".bdg", ".wig"):
        return "coverage"
    if suffix == ".gfa":
        return "gfa" if re.search(r"^[HSLPWE]\t", text, re.MULTILINE) else None
    if suffix == ".hmm":
        return "hmm" if text.startswith("HMMER") else None
    if suffix in HMMER_TABLE_SUFFIXES:
        return "hmmer_table" if re.search(r"^#\s*target name", text, re.MULTILINE) else None
    if name.endswith(".json") and "multiqc" in name:
        return "multiqc" if text.lstrip().startswith("{") else None
    if suffix in BLAST_SUFFIXES or suffix in (".tsv", ".txt"):
        return "blast" if is_blast_tabular(text) else None
    return None


# --------------------------------------------------------------------------- #
# bigWig / bigBed
# --------------------------------------------------------------------------- #

def _bbi(path: Path) -> dict:
    with open(path, "rb") as handle:
        header = handle.read(64)
        if len(header) < 64:
            raise ScienceError(f"{path.name}: truncated bigWig / bigBed header")
        order = "<" if struct.unpack("<I", header[:4])[0] in (BIGWIG_MAGIC, BIGBED_MAGIC) else ">"
        (magic, version, zoom_levels, chrom_tree, full_data, full_index, field_count, defined_fields, autosql,
         total_summary, buffer_size) = struct.unpack(order + "IHHQQQHHQQI", header[:56])
        info = {"type": "bigWig" if magic == BIGWIG_MAGIC else "bigBed", "version": version,
                "zoom_levels": zoom_levels, "compressed": buffer_size > 0, "byte_order": "little" if order == "<"
                else "big", "chromosomes": []}
        if info["type"] == "bigBed":
            info["fields"] = field_count
            info["bed_fields"] = defined_fields
        if total_summary:
            handle.seek(total_summary)
            data = handle.read(40)
            if len(data) == 40:
                covered, low, high, total, squares = struct.unpack(order + "Qdddd", data)
                info["bases_covered"] = covered
                if info["type"] == "bigWig" and covered:
                    mean = total / covered
                    info.update(min=low, max=high, mean=mean,
                                std=max(0.0, squares / covered - mean * mean) ** 0.5)
        if info["type"] == "bigBed" and full_data:
            handle.seek(full_data)
            data = handle.read(8)
            if len(data) == 8:
                info["items"] = struct.unpack(order + "Q", data)[0]
        if autosql:
            handle.seek(autosql)
            text = handle.read(16384).split(b"\x00", 1)[0]
            info["autosql"] = decode(text).strip()
        if chrom_tree:
            info["chromosomes"] = _chrom_tree(handle, chrom_tree, order)
    return info


def _chrom_tree(handle, offset: int, order: str) -> list[tuple[str, int]]:
    handle.seek(offset)
    head = handle.read(32)
    if len(head) < 32:
        return []
    magic, block_size, key_size, value_size, item_count = struct.unpack(order + "IIIIQ", head[:24])
    if magic != CHROM_TREE_MAGIC or value_size != 8 or key_size > 255:
        raise ScienceError("the chromosome tree of the file is damaged")
    found: list[tuple[str, int]] = []
    pending = [offset + 32]
    visited = 0
    while pending and len(found) < min(item_count, MAX_CHROMS) and visited < 100_000:
        visited += 1
        handle.seek(pending.pop(0))
        node = handle.read(4)
        if len(node) < 4:
            break
        leaf, _reserved, count = struct.unpack(order + "BBH", node)
        for _ in range(count):
            key = handle.read(key_size)
            if leaf:
                values = handle.read(8)
                if len(values) < 8:
                    break
                _chrom_id, size = struct.unpack(order + "II", values)
                found.append((decode(key.rstrip(b"\x00")), size))
            else:
                child = handle.read(8)
                if len(child) < 8:
                    break
                pending.append(struct.unpack(order + "Q", child)[0])
    return found


def _describe_bbi(path: Path) -> str:
    info = _bbi(path)
    chroms = info["chromosomes"]
    lines = [f"{info['type']} file {path.name} ({human_bytes(path.stat().st_size)}), version {info['version']}, "
             f"{info['zoom_levels']} zoom levels, {'compressed' if info['compressed'] else 'uncompressed'} data"]
    lines.append(f"Chromosomes: {len(chroms):,}, total size {sum(s for _, s in chroms):,} bp: "
                 + ", ".join(f"{n} {s:,}" for n, s in chroms[:LISTED]) + (" ..." if len(chroms) > LISTED else ""))
    if "bases_covered" in info:
        lines.append(f"Bases covered: {info['bases_covered']:,}")
    if "mean" in info:
        lines.append(f"Values (whole file, from the total summary): min {info['min']:.6g}, max {info['max']:.6g}, "
                     f"mean {info['mean']:.6g}, standard deviation {info['std']:.6g}")
    if "items" in info:
        lines.append(f"Items: {info['items']:,}; fields {info.get('fields')} (BED{info.get('bed_fields')} + "
                     f"{max(0, info.get('fields', 0) - info.get('bed_fields', 0))} extra)")
    if info.get("autosql"):
        lines.append("autoSql schema: " + " ".join(info["autosql"].split())[:600])
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# .2bit
# --------------------------------------------------------------------------- #

def _twobit(path: Path, budget: Budget) -> dict:
    with open(path, "rb") as handle:
        head = handle.read(16)
        if len(head) < 16:
            raise ScienceError(f"{path.name}: truncated .2bit header")
        order = "<" if struct.unpack("<I", head[:4])[0] == TWOBIT_MAGIC else ">"
        _magic, version, count, _reserved = struct.unpack(order + "IIII", head)
        offset_size = 8 if version == 1 else 4
        index = []
        for _ in range(min(count, MAX_TWOBIT_SEQS)):
            size = handle.read(1)
            if not size:
                break
            name = decode(handle.read(size[0]))
            raw = handle.read(offset_size)
            if len(raw) < offset_size:
                break
            index.append((name, struct.unpack(order + ("Q" if offset_size == 8 else "I"), raw)[0]))
        sequences = []
        for done, (name, offset) in enumerate(index):
            handle.seek(offset)
            raw = handle.read(8)
            if len(raw) < 8:
                break
            length, n_blocks = struct.unpack(order + "II", raw)
            n_sizes = struct.unpack(order + f"{n_blocks}I", handle.read(8 * n_blocks)[4 * n_blocks:]) \
                if n_blocks else ()
            raw = handle.read(4)
            masks = struct.unpack(order + "I", raw)[0] if len(raw) == 4 else 0
            m_sizes = struct.unpack(order + f"{masks}I", handle.read(8 * masks)[4 * masks:]) if masks else ()
            sequences.append((name, length, sum(n_sizes), sum(m_sizes)))
            if budget.spent(0, done + 1):
                break
        return {"version": version, "count": count, "sequences": sequences, "stopped": budget.stopped}


def _describe_twobit(path: Path, budget: Budget) -> str:
    info = _twobit(path, budget)
    seqs = info["sequences"]
    total = sum(s[1] for s in seqs)
    lines = [f".2bit sequence file {path.name} ({human_bytes(path.stat().st_size)}), version {info['version']}, "
             f"{info['count']:,} sequences" + (f" ({len(seqs):,} read: {info['stopped']})" if info["stopped"] else "")]
    if total:
        lines.append(f"Total length {total:,} bp; N (gaps) {sum(s[2] for s in seqs):,} bp "
                     f"({100 * sum(s[2] for s in seqs) / total:.2f}%); soft-masked (repeats) "
                     f"{sum(s[3] for s in seqs):,} bp ({100 * sum(s[3] for s in seqs) / total:.2f}%)")
    longest = sorted(seqs, key=lambda s: -s[1])[:LISTED]
    lines.append("Longest: " + ", ".join(f"{n} {length:,}" for n, length, _, _ in longest)
                 + (" ..." if len(seqs) > LISTED else ""))
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# bedGraph / WIG
# --------------------------------------------------------------------------- #

def _coverage(path: Path, budget: Budget) -> dict:
    chroms: Counter = Counter()
    covered = intervals = malformed = 0
    weighted = 0.0
    low, high = float("inf"), float("-inf")
    step = span = 1
    position = 0
    mode = ""
    chrom = ""
    with BoundedReader(path) as reader:
        for raw in reader.lines():
            line = decode(raw).strip()
            if not line or line.startswith(("#", "track", "browser")):
                continue
            if line.startswith(("variableStep", "fixedStep")):
                mode = line.split()[0]
                values = dict(item.split("=", 1) for item in line.split()[1:] if "=" in item)
                chrom = values.get("chrom", "")
                span = int(values.get("span", 1))
                step = int(values.get("step", span))
                position = int(values.get("start", 1))
                continue
            fields = line.split()
            try:
                if mode == "fixedStep":
                    value, start, length = float(fields[0]), position, span
                    position += step
                    name = chrom
                elif mode == "variableStep":
                    start, value, length, name = int(fields[0]), float(fields[1]), span, chrom
                else:
                    name, start, end, value = fields[0], int(fields[1]), int(fields[2]), float(fields[3])
                    length = end - start
            except (ValueError, IndexError):
                malformed += 1
                continue
            intervals += 1
            chroms[name] += 1
            covered += max(0, length)
            weighted += value * max(0, length)
            low, high = min(low, value), max(high, value)
            if budget.spent(reader.read_bytes, intervals):
                break
        estimated = reader.estimate(intervals) if budget.stopped else intervals
    return {"kind": "WIG" if mode else "bedGraph", "intervals": intervals, "estimated": estimated, "chroms": chroms,
            "covered": covered, "mean": weighted / covered if covered else None, "min": low, "max": high,
            "malformed": malformed, "stopped": budget.stopped}


def _describe_coverage(path: Path, budget: Budget) -> str:
    info = _coverage(path, budget)
    count = f"{info['intervals']:,}" + (f" read ({info['stopped']}; whole file ~{info['estimated']:,})"
                                        if info["stopped"] else "")
    lines = [f"{info['kind']} coverage track {path.name} ({human_bytes(path.stat().st_size)})",
             f"Intervals: {count}; bases covered {info['covered']:,}"]
    if info["mean"] is not None:
        lines.append(f"Values: min {info['min']:.6g}, max {info['max']:.6g}, mean weighted by length "
                     f"{info['mean']:.6g}")
    lines.append(f"Chromosomes: {len(info['chroms']):,}: " + ", ".join(
        f"{k} {v:,}" for k, v in info["chroms"].most_common(LISTED)))
    if info["malformed"]:
        lines.append(f"Lines not read (malformed): {info['malformed']:,}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# GFA
# --------------------------------------------------------------------------- #

def n50(lengths: list[int]) -> int:
    """The length L such that segments of length >= L hold at least half of the total."""
    total, running = sum(lengths), 0
    for length in sorted(lengths, reverse=True):
        running += length
        if 2 * running >= total:
            return length
    return 0


def _gfa(path: Path, budget: Budget) -> dict:
    records: Counter = Counter()
    lengths: list[int] = []
    gc = acgt = 0
    version = ""
    unknown_length = 0
    with BoundedReader(path) as reader:
        for raw in reader.lines():
            if not raw or raw.startswith(b"#"):
                continue
            fields = raw.split(b"\t")
            kind = decode(fields[0])
            records[kind] += 1
            if kind == "H":
                for tag in fields[1:]:
                    if tag.startswith(b"VN:Z:"):
                        version = decode(tag[5:])
            elif kind == "S" and len(fields) >= 3:
                # GFA1: S name sequence [tags]; GFA2: S sid slen sequence [tags]
                gfa2 = len(fields) >= 4 and fields[2].isdigit() and not version.startswith("1")
                sequence = fields[3] if gfa2 else fields[2]
                length = int(fields[2]) if gfa2 else None
                if sequence != b"*":
                    length = len(sequence) if length is None else length
                    upper = sequence.upper()
                    gc += upper.count(b"G") + upper.count(b"C")
                    acgt += sum(upper.count(base) for base in (b"A", b"C", b"G", b"T"))
                else:
                    for tag in fields[3:]:
                        if tag.startswith(b"LN:i:"):
                            length = int(tag[5:])
                if length is None:
                    unknown_length += 1
                else:
                    lengths.append(length)
            if budget.spent(reader.read_bytes, sum(records.values())):
                break
    return {"version": version, "records": records, "lengths": lengths, "gc": gc, "acgt": acgt,
            "unknown_length": unknown_length, "stopped": budget.stopped}


def _describe_gfa(path: Path, budget: Budget) -> str:
    info = _gfa(path, budget)
    records, lengths = info["records"], info["lengths"]
    lines = [f"GFA assembly graph {path.name} ({human_bytes(path.stat().st_size)})"
             + (f", version {info['version']}" if info["version"] else "")
             + (f" ({info['stopped']})" if info["stopped"] else "")]
    lines.append(f"Segments {records['S']:,}; links {records['L'] + records['E']:,}; paths {records['P'] + records['O']:,}"
                 f"; walks {records['W']:,}; containments {records['C']:,}")
    if lengths:
        lines.append(f"Segment length: total {sum(lengths):,} bp, N50 {n50(lengths):,}, longest {max(lengths):,}, "
                     f"median {int(statistics.median(lengths)):,}")
    if info["acgt"]:
        lines.append(f"GC content of the stored sequences: {100 * info['gc'] / info['acgt']:.2f}%")
    if info["unknown_length"]:
        lines.append(f"Segments without a sequence or LN tag: {info['unknown_length']:,}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# BLAST tabular
# --------------------------------------------------------------------------- #

def _describe_blast(path: Path, budget: Budget) -> str:
    best: dict[str, tuple[float, float, str, float]] = {}
    subjects: set[str] = set()
    identities: list[float] = []
    hits = malformed = 0
    with BoundedReader(path) as reader:
        for raw in reader.lines():
            line = decode(raw)
            if not line.strip() or line.startswith("#"):
                continue
            fields = line.split("\t")
            if not _blast_row(fields):
                malformed += 1
                continue
            hits += 1
            query, subject, identity = fields[0], fields[1], float(fields[2])
            evalue, bits = float(fields[10]), float(fields[11])
            if len(subjects) < 1_000_000:
                subjects.add(subject)
            if len(identities) < 1_000_000:
                identities.append(identity)
            if query not in best or (evalue, -bits) < (best[query][0], -best[query][1]):
                best[query] = (evalue, bits, subject, identity)
            if budget.spent(reader.read_bytes, hits):
                break
    lines = [f"BLAST tabular output (outfmt 6: qseqid sseqid pident length mismatch gapopen qstart qend sstart send "
             f"evalue bitscore) {path.name} ({human_bytes(path.stat().st_size)})"
             + (f" ({budget.stopped})" if budget.stopped else ""),
             f"Hits {hits:,}; queries with hits {len(best):,}; distinct subjects {len(subjects):,}"]
    if identities:
        lines.append(f"Identity %: mean {statistics.fmean(identities):.2f}, median {statistics.median(identities):.2f},"
                     f" min {min(identities):.2f}, max {max(identities):.2f}")
    lines.append("Best hit per query (lowest e-value): " + "; ".join(
        f"{q} -> {s} ({ident:.1f}% id, e {e:.2g}, {b:g} bits)"
        for q, (e, b, s, ident) in sorted(best.items(), key=lambda kv: (kv[1][0], -kv[1][1]))[:LISTED]))
    if malformed:
        lines.append(f"Lines not read (not 12 BLAST columns): {malformed:,}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# HMMER
# --------------------------------------------------------------------------- #

def _describe_hmm(path: Path, budget: Budget) -> str:
    models: list[dict] = []
    current: dict = {}
    formats: Counter = Counter()
    with BoundedReader(path) as reader:
        for raw in reader.lines():
            line = decode(raw)
            if line.startswith("HMMER"):
                formats[line.split()[0]] += 1
                current = {}
            elif line.startswith("//"):
                if current:
                    models.append(current)
                current = {}
                if budget.spent(reader.read_bytes, len(models)):
                    break
            elif line[:4] in ("NAME", "ACC ", "DESC", "LENG", "ALPH"):
                current[line[:4].strip()] = line[4:].strip()
    lengths = [int(m["LENG"]) for m in models if m.get("LENG", "").isdigit()]
    lines = [f"HMMER profile file {path.name} ({human_bytes(path.stat().st_size)}), "
             + ", ".join(f"{k} x{v}" for k, v in formats.items()) + (f" ({budget.stopped})" if budget.stopped else ""),
             f"Models: {len(models):,}; alphabets: " + ", ".join(
                 f"{k} {v:,}" for k, v in Counter(m.get("ALPH", "?") for m in models).most_common())]
    if lengths:
        lines.append(f"Model length (match states): min {min(lengths)}, median {int(statistics.median(lengths))}, "
                     f"max {max(lengths)}")
    lines.append("Models: " + "; ".join(
        f"{m.get('NAME', '?')}" + (f" {m['ACC']}" if m.get("ACC") else "") + (f" ({m['LENG']})" if m.get("LENG") else "")
        + (f" {m['DESC'][:60]}" if m.get("DESC") else "") for m in models[:LISTED])
        + (" ..." if len(models) > LISTED else ""))
    return "\n".join(lines)


def _describe_hmmer_table(path: Path, budget: Budget) -> str:
    rows: list[tuple[float, float, str, str]] = []
    program = ""
    domains = False
    with BoundedReader(path) as reader:
        for raw in reader.lines():
            line = decode(raw)
            if line.startswith("#"):
                if line.startswith("# Program:"):
                    program = line.split(":", 1)[1].strip()
                if "qlen" in line and "tlen" in line:
                    domains = True
                continue
            fields = line.split()
            try:
                # tblout: target, tacc, query, qacc, full E-value, score...; domtblout: target, tacc, tlen, query,
                # qacc, qlen, full E-value, score...
                if domains:
                    rows.append((float(fields[6]), float(fields[7]), fields[0], fields[3]))
                else:
                    rows.append((float(fields[4]), float(fields[5]), fields[0], fields[2]))
            except (ValueError, IndexError):
                continue
            if budget.spent(reader.read_bytes, len(rows)):
                break
    kind = "--domtblout (per domain)" if domains else "--tblout (per sequence)"
    lines = [f"HMMER table {kind} {path.name}" + (f" from {program}" if program else "")
             + (f" ({budget.stopped})" if budget.stopped else ""),
             f"Rows {len(rows):,}; targets {len({r[2] for r in rows}):,}; queries {len({r[3] for r in rows}):,}; "
             f"rows with full-sequence E-value <= 1e-5: {sum(r[0] <= 1e-5 for r in rows):,}"]
    lines.append("Best rows (lowest E-value): " + "; ".join(
        f"{t} vs {q} (E {e:.2g}, score {s:g})" for e, s, t, q in sorted(rows, key=lambda r: (r[0], -r[1]))[:LISTED]))
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# MultiQC
# --------------------------------------------------------------------------- #

def _describe_multiqc(path: Path) -> str:
    check_size(path, MAX_JSON_BYTES, ScienceError, "{name} is larger than {mb} MB")
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except ValueError as exc:
        raise ScienceError(f"{path.name}: not valid JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise ScienceError(f"{path.name}: not a MultiQC data file")
    version = data.get("config_version") or data.get("multiqc_version") or "?"
    modules = list((data.get("report_data_sources") or {}).keys())
    samples: set[str] = set()
    metrics: dict[str, list[float]] = {}
    for block in data.get("report_general_stats_data") or []:
        if not isinstance(block, dict):
            continue
        for sample, values in block.items():
            samples.add(str(sample))
            for key, value in (values or {}).items() if isinstance(values, dict) else ():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    metrics.setdefault(str(key), []).append(float(value))
    lines = [f"MultiQC data {path.name} ({human_bytes(path.stat().st_size)}), MultiQC {version}"
             + (f", created {data['report_creation_date']}" if data.get("report_creation_date") else ""),
             f"Modules ({len(modules)}): " + ", ".join(modules[:30]),
             f"Samples in the general statistics: {len(samples):,}: " + ", ".join(sorted(samples)[:LISTED])
             + (" ..." if len(samples) > LISTED else "")]
    for key, values in list(metrics.items())[:25]:
        lines.append(f"  {key}: n {len(values)}, min {min(values):.6g}, median {statistics.median(values):.6g}, "
                     f"max {max(values):.6g}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Entry points
# --------------------------------------------------------------------------- #

def describe(path: Path, budget: Budget, kind: str) -> str:
    if kind == "bbi":
        return _describe_bbi(path)
    if kind == "twobit":
        return _describe_twobit(path, budget)
    if kind == "coverage":
        return _describe_coverage(path, budget)
    if kind == "gfa":
        return _describe_gfa(path, budget)
    if kind == "blast":
        return _describe_blast(path, budget)
    if kind == "hmm":
        return _describe_hmm(path, budget)
    if kind == "hmmer_table":
        return _describe_hmmer_table(path, budget)
    if kind == "multiqc":
        return _describe_multiqc(path)
    raise ScienceError(f"{path.name}: unknown genomics format {kind}")


def short_description(path: Path, budget: Budget, kind: str) -> str:
    text = describe(path, budget, kind).splitlines()
    return "; ".join(text[:2])
