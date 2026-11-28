"""
Readers (and two writers) of the sequence files the computations work on, pure Python, bounded and untrusted-safe:

  FASTA                 records (name, description, sequence)
  GenBank .gb / .gbk    LOCUS (name, length, topology), DEFINITION, FEATURES (type, location, strand, qualifiers),
                        ORIGIN sequence
  EMBL .embl            ID (topology), DE, FT features, SQ sequence
  SnapGene .dna         packets: DNA (topology flag + sequence), features XML (name, type, ranges, strand)
  Sanger .ab1 (ABIF)    base calls (PBAS), qualities (PCON), peak positions, sample name, run date; Mott trimming
  alignments            Clustal .aln, Stockholm .sto, PHYLIP (sequential / interleaved, relaxed names), Nexus
                        MATRIX blocks, aligned FASTA; statistics: identity, conserved columns, gaps, consensus
  Newick .nwk / .tree   leaves, internal nodes, branch lengths, depth (a tree is checked, never evaluated)

  write_fasta / write_genbank   new files only (the caller picks a free name in the chat's outputs folder)

Coordinates are 1-based and inclusive as in the files. Everything raises BioError with the reason on a bad file.
"""

from __future__ import annotations

import re
import struct
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree.ElementTree import ParseError

from engine.domains.science.bioinformatics import BioError
from engine.formats.common.safety import UnsafeDocument, safe_xml

MAX_FILE_BYTES = 64 * 1024 * 1024          # sequence / alignment / trace files read whole (larger: use the programs)
SEQUENCE_SUFFIXES = {".fa": "fasta", ".fasta": "fasta", ".fna": "fasta", ".faa": "fasta", ".ffn": "fasta",
                     ".fas": "fasta", ".gb": "genbank", ".gbk": "genbank", ".genbank": "genbank", ".gbff": "genbank",
                     ".embl": "embl", ".dna": "snapgene", ".ab1": "abi", ".abi": "abi", ".seq": "fasta"}
ALIGNMENT_SUFFIXES = {".aln": "clustal", ".clustal": "clustal", ".sto": "stockholm", ".stk": "stockholm",
                      ".phy": "phylip", ".phylip": "phylip", ".nex": "nexus", ".nexus": "nexus", ".afa": "fasta",
                      ".mfa": "fasta"}
TREE_SUFFIXES = (".nwk", ".newick", ".tree", ".tre", ".treefile")


@dataclass
class Feature:
    type: str
    start: int
    end: int
    strand: int = 1
    location: str = ""
    qualifiers: dict[str, str] = field(default_factory=dict)

    @property
    def label(self) -> str:
        for key in ("label", "gene", "product", "name", "locus_tag", "note"):
            if self.qualifiers.get(key):
                return self.qualifiers[key]
        return self.type

    def to_dict(self) -> dict:
        return {"type": self.type, "label": self.label, "start": self.start, "end": self.end,
                "strand": "+" if self.strand >= 0 else "-", "location": self.location}


@dataclass
class Record:
    name: str
    seq: str
    description: str = ""
    circular: bool = False
    features: list[Feature] = field(default_factory=list)
    format: str = ""
    extra: dict = field(default_factory=dict)

    def summary(self) -> dict:
        return {"name": self.name, "length": len(self.seq), "topology": "circular" if self.circular else "linear",
                "description": self.description[:300], "format": self.format, "features": len(self.features),
                **({"details": self.extra} if self.extra else {})}


def _read_bytes(path: Path) -> bytes:
    path = Path(path)
    if not path.is_file():
        raise BioError(f"file not found: {path}")
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise BioError(f"{path.name} is {size / 1e6:.0f} MB: too large to read whole here (use bio_run with seqkit / "
                       "samtools, or inspect_file for a bounded description)")
    return path.read_bytes()


def _text(path: Path) -> str:
    data = _read_bytes(path)
    if path.name.endswith(".gz"):
        import gzip
        import io

        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:     # capped read: a small .gz can expand to GBs
            data = stream.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise BioError(f"{path.name} expands beyond {MAX_FILE_BYTES // 2**20} MB: use bio_run with seqkit / "
                           "samtools for files this large")
    return data.decode("utf-8", errors="replace")


def format_of(path: Path | str) -> str:
    name = Path(str(path)).name.lower()
    if name.endswith(".gz"):
        name = name[:-3]
    suffix = Path(name).suffix
    return SEQUENCE_SUFFIXES.get(suffix) or ALIGNMENT_SUFFIXES.get(suffix) or ("newick" if name.endswith(TREE_SUFFIXES)
                                                                             else "")


# --- FASTA ------------------------------------------------------------------------------------------------------

def parse_fasta(text: str) -> list[Record]:
    records: list[Record] = []
    name, description, chunks = None, "", []
    for line in str(text).splitlines():
        if line.startswith(">"):
            if name is not None:
                records.append(Record(name, "".join(chunks).upper(), description, format="fasta"))
            header = line[1:].strip()
            name, _, description = header.partition(" ")
            chunks = []
        elif name is not None and not line.startswith(";"):
            chunks.append(re.sub(r"[^A-Za-z*\-.]", "", line))
    if name is not None:
        records.append(Record(name, "".join(chunks).upper(), description, format="fasta"))
    if not records:
        sequence = re.sub(r"[^A-Za-z*\-.]", "", str(text))
        if sequence:
            records.append(Record("sequence", sequence.upper(), format="raw"))
    return records


# --- locations ----------------------------------------------------------------------------------------------------

def parse_location(text: str) -> tuple[int, int, int]:
    """start, end, strand of a GenBank / EMBL location (join / order spans flattened to their extent)."""
    numbers = [int(n) for n in re.findall(r"\d+", re.sub(r"[A-Za-z0-9_.]+:", "", text))]
    if not numbers:
        raise BioError(f"location without positions: {text!r}")
    stripped = text.strip()
    # complement(join(...)) or join(complement(a..b),complement(c..d)): every span on the reverse strand
    on_reverse = re.sub(r"complement\([^()]*\)", "", stripped)
    strand = -1 if stripped.startswith("complement") or ("complement" in stripped
                                                           and not re.search(r"\d", on_reverse)) else 1
    return min(numbers), max(numbers), strand


def _feature_table(lines: list[str]) -> list[Feature]:
    """GenBank FEATURES / EMBL FT lines: the key in columns 6-21, the location and qualifiers from column 22."""
    features: list[Feature] = []
    current: Feature | None = None
    key = ""
    for raw in lines:
        head, body = raw[5:21].strip(), raw[21:].strip()
        if head:
            start, end, strand = parse_location(body)
            current = Feature(head, start, end, strand, body)
            features.append(current)
            key = ""
        elif current is None or not body:
            continue
        elif body.startswith("/"):
            key, _, value = body[1:].partition("=")
            current.qualifiers[key] = value.strip().strip('"')
        elif key:
            current.qualifiers[key] = (current.qualifiers[key] + " " + body.strip('"')).strip()
        else:                                          # a location continued on the next line
            current.location += body
            current.start, current.end, current.strand = parse_location(current.location)
    return features


def parse_genbank(text: str) -> list[Record]:
    records = []
    for chunk in re.split(r"^//\s*$", str(text), flags=re.MULTILINE):
        if "LOCUS" not in chunk:
            continue
        lines = chunk.strip("\n").splitlines()
        locus = next((line for line in lines if line.startswith("LOCUS")), "")
        parts = locus.split()
        name = parts[1] if len(parts) > 1 else "record"
        circular = bool(re.search(r"\bcircular\b", locus, re.IGNORECASE))
        description, in_definition, features, in_features, sequence, in_origin = [], False, [], False, [], False
        for line in lines:
            if line.startswith("DEFINITION"):
                description.append(line[12:].strip())
                in_definition = True
                continue
            if in_definition and line.startswith(" " * 12):
                description.append(line.strip())
                continue
            in_definition = False
            if line.startswith("FEATURES"):
                in_features = True
                continue
            if line.startswith("ORIGIN"):
                in_features, in_origin = False, True
                continue
            if in_features:
                if line and not line.startswith(" "):
                    in_features = False
                else:
                    features.append(line)
            elif in_origin:
                sequence.append(re.sub(r"[^A-Za-z]", "", line))
        records.append(Record(name, "".join(sequence).upper(), " ".join(description), circular,
                              _feature_table(features), "genbank"))
    if not records:
        raise BioError("no GenBank record (LOCUS ... //) found")
    return records


def parse_embl(text: str) -> list[Record]:
    records = []
    for chunk in re.split(r"^//\s*$", str(text), flags=re.MULTILINE):
        lines = chunk.strip("\n").splitlines()
        ident = next((line for line in lines if line.startswith("ID")), "")
        if not ident:
            continue
        name = ident[5:].split(";")[0].strip() or "record"
        circular = bool(re.search(r"\bcircular\b", ident, re.IGNORECASE))
        description = " ".join(line[5:].strip() for line in lines if line.startswith("DE"))
        feature_lines = [line for line in lines if line.startswith("FT")]
        sequence, in_seq = [], False
        for line in lines:
            if line.startswith("SQ"):
                in_seq = True
                continue
            if in_seq and line.startswith("  "):
                sequence.append(re.sub(r"[^A-Za-z]", "", line))
        records.append(Record(name, "".join(sequence).upper(), description, circular,
                              _feature_table(feature_lines), "embl"))
    if not records:
        raise BioError("no EMBL record (ID ... //) found")
    return records


# --- SnapGene -------------------------------------------------------------------------------------------------------

def parse_snapgene(data: bytes) -> Record:
    """SnapGene .dna: a sequence of packets [type: 1 byte][length: 4 bytes big-endian][data]."""
    if len(data) < 5 or data[0] != 0x09 or b"SnapGene" not in data[:20]:
        raise BioError("not a SnapGene .dna file (no SnapGene cookie)")
    offset, seq, circular, features, notes = 0, "", False, [], {}
    while offset + 5 <= len(data):
        kind = data[offset]
        (length,) = struct.unpack(">I", data[offset + 1:offset + 5])
        body = data[offset + 5:offset + 5 + length]
        offset += 5 + length
        if kind == 0x00 and body:
            circular = bool(body[0] & 0x01)
            seq = body[1:].decode("ascii", errors="replace").upper()
        elif kind == 0x0A:
            try:
                root = safe_xml(body.decode("utf-8", errors="replace"))
            except (ParseError, UnsafeDocument):
                continue
            for item in root.iter("Feature"):
                ranges = [segment.get("range", "") for segment in item.iter("Segment") if segment.get("range")]
                numbers = [int(n) for r in ranges for n in re.findall(r"\d+", r)]
                if not numbers:
                    continue
                strand = -1 if item.get("directionality") == "2" else 1
                features.append(Feature(item.get("type", "misc_feature"), min(numbers), max(numbers), strand,
                                        ",".join(ranges), {"label": item.get("name", "")}))
        elif kind == 0x06:
            try:
                root = safe_xml(body.decode("utf-8", errors="replace"))
                notes = {child.tag: (child.text or "").strip()[:200] for child in root if (child.text or "").strip()}
            except (ParseError, UnsafeDocument):
                pass
    if not seq:
        raise BioError("SnapGene file without a DNA packet")
    return Record(notes.get("Description", "") or "snapgene", seq, notes.get("Description", ""), circular, features,
                  "snapgene", {k: v for k, v in notes.items() if k in ("Type", "Created", "LastModified")})


# --- Sanger traces (ABIF) ------------------------------------------------------------------------------------------

def _abif_entries(data: bytes) -> dict[str, tuple[int, int, int, bytes]]:
    if data[:4] != b"ABIF":
        raise BioError("not an ABIF trace (.ab1): the ABIF signature is missing")
    if len(data) < 30:
        raise BioError("truncated ABIF trace (.ab1): the header is incomplete")
    _, _, _, _, count, _, directory = struct.unpack(">4sihhiii", data[6:30])
    entries = {}
    for i in range(min(count, 4096)):
        start = directory + 28 * i
        if start + 28 > len(data):
            break
        name, number, kind, size, elements, total, where = struct.unpack(">4sihhiii", data[start:start + 24])
        raw = data[start + 20:start + 24] if total <= 4 else data[where:where + total]
        entries[f"{name.decode('latin-1')}{number}"] = (kind, size, elements, raw)
    return entries


def mott_trim(qualities: list[int], cutoff: float = 0.05) -> tuple[int, int]:
    """The best-scoring segment of (cutoff - error probability): 0-based start, exclusive end (Phred / Mott)."""
    best, best_range, score, start = 0.0, (0, 0), 0.0, 0
    for i, q in enumerate(qualities):
        score += cutoff - 10 ** (-q / 10)
        if score <= 0:
            score, start = 0.0, i + 1
        elif score > best:
            best, best_range = score, (start, i + 1)
    return best_range


def parse_abi(data: bytes) -> Record:
    entries = _abif_entries(data)
    bases = entries.get("PBAS2") or entries.get("PBAS1")
    if bases is None:
        raise BioError("ABIF trace without base calls (PBAS)")
    seq = bases[3].decode("latin-1").upper()
    qualities = list(entries["PCON2"][3]) if "PCON2" in entries else []

    def pstring(key: str) -> str:
        entry = entries.get(key)
        if not entry or not entry[3]:
            return ""
        raw = entry[3]
        return raw[1:1 + raw[0]].decode("latin-1", errors="replace") if entry[0] == 18 else \
            raw.decode("latin-1", errors="replace").strip("\x00")

    sample = pstring("SMPL1") or pstring("TUBE1") or "trace"
    extra = {"sample": sample, "instrument": pstring("MCHN1"), "base_order": pstring("FWO_1")}
    if "RUND1" in entries and len(entries["RUND1"][3]) >= 4:
        year, month, day = struct.unpack(">hbb", entries["RUND1"][3][:4])
        extra["run_date"] = f"{year:04d}-{month:02d}-{day:02d}"
    if qualities:
        start, end = mott_trim(qualities)
        extra.update(mean_quality=round(sum(qualities) / len(qualities), 2),
                     q20_bases=sum(1 for q in qualities if q >= 20),
                     trimmed_region=f"{start + 1}-{end}" if end else "none above the cutoff",
                     trimmed_length=end - start)
    return Record(sample, seq, "Sanger trace", False, [], "abi", {k: v for k, v in extra.items() if v != ""})


def read_sequences(path: Path) -> list[Record]:
    """Every record of a sequence file (FASTA, GenBank, EMBL, SnapGene, ABIF), by extension then by content."""
    path = Path(path)
    kind = format_of(path)
    if kind == "snapgene":
        return [parse_snapgene(_read_bytes(path))]
    if kind == "abi":
        return [parse_abi(_read_bytes(path))]
    text = _text(path)
    head = text.lstrip()[:200]
    if kind == "genbank" or head.startswith("LOCUS"):
        return parse_genbank(text)
    if kind == "embl" or head.startswith("ID   "):
        return parse_embl(text)
    records = parse_fasta(text)
    if not records:
        raise BioError(f"no sequence found in {path.name}")
    return records


# --- alignments ---------------------------------------------------------------------------------------------------

def _ordered(pairs: list[tuple[str, str]]) -> list[Record]:
    order: dict[str, list[str]] = {}
    for name, chunk in pairs:
        order.setdefault(name, []).append(chunk)
    return [Record(name, "".join(chunks).upper().replace(".", "-"), format="alignment")
            for name, chunks in order.items()]


def parse_alignment(text: str, kind: str = "") -> list[Record]:
    text = str(text)
    head = text.lstrip()[:200].upper()
    if not kind:
        kind = ("clustal" if head.startswith(("CLUSTAL", "MUSCLE")) else "stockholm" if head.startswith("# STOCKHOLM")
                else "nexus" if head.startswith("#NEXUS") else "fasta" if head.startswith(">")
                else "phylip" if re.match(r"^\s*\d+\s+\d+", text) else "")
    if kind == "fasta":
        records = parse_fasta(text)
    elif kind == "clustal":
        pairs = []
        for line in text.splitlines()[1:]:
            if not line.strip() or line.startswith((" ", "\t")):
                continue
            parts = line.split()
            if len(parts) >= 2:
                pairs.append((parts[0], parts[1]))
        records = _ordered(pairs)
    elif kind == "stockholm":
        pairs = [tuple(line.split()[:2]) for line in text.splitlines()
                 if line.strip() and not line.startswith("#") and line.strip() != "//" and len(line.split()) >= 2]
        records = _ordered(pairs)                                          # type: ignore[arg-type]
    elif kind == "phylip":
        lines = [line for line in text.splitlines() if line.strip()]
        count, length = (int(n) for n in lines[0].split()[:2])
        names, chunks = [], []
        for line in lines[1:1 + count]:
            name, _, rest = line.strip().partition(" ") if " " in line.strip() else (line[:10], "", line[10:])
            names.append(name.strip())
            chunks.append([re.sub(r"\s", "", rest)])
        block = 0
        for line in lines[1 + count:]:                                     # interleaved blocks
            chunks[block % count].append(re.sub(r"\s", "", line))
            block += 1
        records = [Record(n, "".join(c).upper(), format="alignment") for n, c in zip(names, chunks)]
        if any(len(r.seq) != length for r in records):
            raise BioError(f"PHYLIP header says {length} columns but the sequences differ")
    elif kind == "nexus":
        match = re.search(r"\bMATRIX\b(.*?);", text, re.IGNORECASE | re.DOTALL)
        if not match:
            raise BioError("Nexus file without a MATRIX block")
        pairs = []
        for line in match.group(1).splitlines():
            line = re.sub(r"\[.*?\]", "", line).strip()
            if not line:
                continue
            quoted = re.match(r"'([^']+)'\s+(.*)", line)
            name, rest = (quoted.group(1), quoted.group(2)) if quoted else (line.split()[0], " ".join(line.split()[1:]))
            pairs.append((name, re.sub(r"\s", "", rest)))
        records = _ordered(pairs)
    else:
        raise BioError("alignment format not recognised (Clustal, Stockholm, PHYLIP, Nexus, aligned FASTA)")
    if len(records) < 2:
        raise BioError("an alignment needs at least two sequences")
    return records


def read_alignment(path: Path) -> list[Record]:
    path = Path(path)
    kind = ALIGNMENT_SUFFIXES.get(Path(path.name.lower().removesuffix(".gz")).suffix, "")
    return parse_alignment(_text(path), kind)


def alignment_stats(records: list[Record]) -> dict:
    """Columns, identity (mean pairwise over the shared non-gap columns), conserved columns, gaps, consensus."""
    lengths = {len(r.seq) for r in records}
    if len(lengths) != 1:
        raise BioError("the sequences have different lengths: this is not an alignment (align them first)")
    length = lengths.pop()
    conserved, gapped, consensus = 0, 0, []
    for column in zip(*(r.seq for r in records)):
        letters = Counter(c for c in column if c not in "-.?")
        if any(c in "-." for c in column):
            gapped += 1
        if letters and len(letters) == 1 and sum(letters.values()) == len(column):
            conserved += 1
        top = letters.most_common(1)
        consensus.append(top[0][0] if top and top[0][1] > len(column) / 2 else ("-" if not letters else "X"))
    identities = []
    for i in range(len(records)):
        for j in range(i + 1, len(records)):
            shared = [(a, b) for a, b in zip(records[i].seq, records[j].seq) if a not in "-." and b not in "-."]
            if shared:
                identities.append(100.0 * sum(a == b for a, b in shared) / len(shared))
    return {"sequences": len(records), "columns": length, "conserved_columns": conserved,
            "conserved_percent": round(100.0 * conserved / length, 2) if length else 0.0,
            "columns_with_gaps": gapped,
            "mean_pairwise_identity_percent": round(sum(identities) / len(identities), 2) if identities else None,
            "min_pairwise_identity_percent": round(min(identities), 2) if identities else None,
            "consensus_majority": "".join(consensus),
            "names": [r.name for r in records][:200],
            "method": "identity over the columns where both sequences have a residue; consensus = the residue of more "
                      "than half of the sequences, else X"}


# --- Newick ---------------------------------------------------------------------------------------------------------

def parse_newick(text: str) -> dict:
    """Shape of a Newick tree (one tree; the first when several)."""
    tree = str(text).strip()
    tree = re.sub(r"\[[^\]]*\]", "", tree)                               # comments
    end = tree.find(";")
    if end < 0:
        raise BioError("a Newick tree ends with ';'")
    tree = tree[:end]
    depth = max_depth = 0
    for char in tree:
        if char == "(":
            depth += 1
            max_depth = max(max_depth, depth)
        elif char == ")":
            depth -= 1
            if depth < 0:
                raise BioError("unbalanced parentheses in the Newick tree")
    if depth:
        raise BioError("unbalanced parentheses in the Newick tree")
    leaves = re.findall(r"(?:(?<=[(,])|^)\s*('[^']*'|[^(),:;\s]+)\s*(?=[:,)]|$)", tree)
    lengths = [float(x) for x in re.findall(r":\s*([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", tree)]
    supports = re.findall(r"\)\s*([\d.]+)\s*(?=[:,);]|$)", tree)
    return {"leaves": len(leaves), "leaf_names": [name.strip("'") for name in leaves][:500],
            "internal_nodes": tree.count("("), "max_nesting_depth": max_depth,
            "branch_lengths": len(lengths), "total_branch_length": round(sum(lengths), 6) if lengths else None,
            "longest_branch": max(lengths) if lengths else None,
            "node_supports": [float(s) for s in supports][:500],
            "rooted_hint": "binary root" if tree.startswith("(") and _top_level_children(tree) == 2 else
            "unrooted (three or more children at the top)" if _top_level_children(tree) >= 3 else "single node"}


def _top_level_children(tree: str) -> int:
    depth, count = 0, 0
    for char in tree:
        if char == "(":
            depth += 1
            if depth == 1:
                count = 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 1:
            count += 1
    return count


def read_tree(path: Path) -> dict:
    return parse_newick(_text(Path(path)))


# --- writers ----------------------------------------------------------------------------------------------------------

def fasta_text(records: list[Record], width: int = 70) -> str:
    out = []
    for record in records:
        header = f">{record.name}" + (f" {record.description}" if record.description else "")
        out.append(header)
        out += [record.seq[i:i + width] for i in range(0, len(record.seq), width)] or [""]
    return "\n".join(out) + "\n"


def genbank_text(record: Record, molecule: str = "DNA") -> str:
    """A minimal valid GenBank flat file (LOCUS, DEFINITION, FEATURES with simple locations, ORIGIN)."""
    name = re.sub(r"[^\w.-]", "_", record.name)[:16] or "construct"
    topology = "circular" if record.circular else "linear"
    lines = [f"LOCUS       {name:<16} {len(record.seq):>11} bp    {molecule:<6}  {topology:<8} SYN",
             f"DEFINITION  {record.description or name}.", "FEATURES             Location/Qualifiers",
             f"     source          1..{len(record.seq)}", '                     /mol_type="other DNA"']
    for feature in record.features:
        span = f"{feature.start}..{feature.end}"
        location = f"complement({span})" if feature.strand < 0 else span
        lines.append(f"     {feature.type[:15]:<15} {location}")
        for key, value in feature.qualifiers.items():
            lines.append(f'                     /{key}="{str(value).replace(chr(34), chr(39))[:200]}"')
    lines.append("ORIGIN")
    seq = record.seq.lower()
    for i in range(0, len(seq), 60):
        blocks = " ".join(seq[j:j + 10] for j in range(i, min(i + 60, len(seq)), 10))
        lines.append(f"{i + 1:>9} {blocks}")
    lines.append("//")
    return "\n".join(lines) + "\n"
