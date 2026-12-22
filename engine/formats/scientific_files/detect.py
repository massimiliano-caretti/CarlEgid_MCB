"""
Which scientific family a file belongs to. inspect_file asks for every file, so a check reads a few KB at most (the
first decompressed KB of a .gz), and a suffix alone never claims a file another reader owns when the content says
otherwise:

  sequence    .fa .fasta .fna .faa .ffn .frn .fas .fq .fastq (also .gz / .bgz / .bz2 / .xz), first byte ">" or "@"
  alignment   .sam (header "@HD" / "@SQ" or 11 tab fields), .bam (BGZF holding "BAM\\1"), .cram ("CRAM" magic)
  variants    .vcf(.gz) starting "##fileformat=VCF" (a vCard .vcf is not), .bcf ("BCF\\2", BGZF or plain)
  features    .bed / .gff / .gff3 / .gtf (.gz): tab-separated lines with integer coordinates
  singlecell  .h5ad / .loom (HDF5 signature), .mtx(.gz) starting "%%MatrixMarket"
  structure   .pdb / .ent (PDB records; a Palm database .pdb is not), .cif / .mmcif ("data_" with "_atom_site")
  fits        .fits .fit .fts .fz with the "SIMPLE  =" card (a Garmin .fit is not)
  spectrum    .jdx .dx .jcamp ("##TITLE=" / "##JCAMP"), OMNIC .spa, Galactic .spc, Bruker OPUS (numeric
              extension, magic 0a0afefe), .csv / .txt / .dat / .xy / .prn with two numeric columns whose first runs
              monotonically through the mid-infrared (400-4000 cm-1)
  slide       .svs .ndpi .mrxs .scn .vms .vmu .bif, and .tif / .tiff / .btf (OME-TIFF too) only when pyramidal
  instrument  ANDI .cdf (netCDF 3 with chromatography / MS variables), .mzML ("<mzML"), .xrdml ("xrdMeasurements"),
              a Bruker TopSpin "1r" with its "procs" next to it, a raw "fid" with its "acqus" next to it:
              engine/formats/scientific_files/instruments.py
  genomics    bigWig / bigBed (BBI magic), .2bit (magic), bedGraph / WIG, GFA ("S" / "L" records), HMMER .hmm
              ("HMMER" first line) and --tblout / --domtblout tables, multiqc*.json, BLAST tabular (12 typed columns;
              .m8 .b6 .blast6 .outfmt6 .blast*, and .tsv / .txt only with exactly that layout): see
              engine/domains/science/bioinformatics/formats/genomics.py
"""

from __future__ import annotations

import bz2
import gzip
import lzma
import re
import zlib
from pathlib import Path

COMPRESSED = (".gz", ".bgz", ".bz2", ".xz")
SEQUENCE_SUFFIXES = (".fa", ".fasta", ".fna", ".faa", ".ffn", ".frn", ".fas", ".fq", ".fastq")
FEATURE_SUFFIXES = (".bed", ".gff", ".gff3", ".gtf")
STRUCTURE_SUFFIXES = (".pdb", ".ent", ".cif", ".mmcif")
FITS_SUFFIXES = (".fits", ".fit", ".fts", ".fz")
JCAMP_SUFFIXES = (".jdx", ".dx", ".jcamp", ".jcm")
SPECTRUM_TABLE_SUFFIXES = (".csv", ".txt", ".dat", ".xy", ".prn", ".tsv")
SLIDE_SUFFIXES = (".svs", ".ndpi", ".mrxs", ".scn", ".vms", ".vmu", ".bif")
TIFF_SUFFIXES = (".tif", ".tiff", ".btf", ".tf8")
INSTRUMENT_SUFFIXES = (".cdf", ".mzml", ".xrdml")      # instruments.py (kept here: no import for other files)
PDB_RECORDS = ("HEADER", "TITLE ", "COMPND", "SOURCE", "REMARK", "ATOM  ", "HETATM", "CRYST1", "MODEL ", "EXPDTA",
               "SEQRES", "AUTHOR", "KEYWDS", "ORIGX1", "SCALE1", "HELIX ", "SHEET ", "DBREF ")
OPUS_MAGIC = b"\x0a\x0a\xfe\xfe"
HEAD_BYTES = 8192
SPECTRUM_TABLE_BYTES = 16 * 1024               # read at the start and at the end to recognise a two-column spectrum


def _raw_head(path: Path, size: int) -> bytes:
    try:
        with open(path, "rb") as handle:
            return handle.read(size)
    except OSError:
        return b""


def plain_suffixes(path: Path | str) -> tuple[str, str]:
    """(the suffix without the compression one, the compression suffix or "")."""
    name = Path(path).name.lower()
    for codec in COMPRESSED:
        if name.endswith(codec):
            return Path(name[:-len(codec)]).suffix, codec
    return Path(name).suffix, ""


def decompressed_head(path: Path, size: int = HEAD_BYTES) -> bytes:
    """The first `size` bytes of the content, decompressed when the file is gzip / bz2 / xz (by magic)."""
    raw = _raw_head(path, 6)
    try:
        if raw[:2] == b"\x1f\x8b":
            with gzip.open(path, "rb") as handle:
                return handle.read(size)
        if raw[:3] == b"BZh":
            with bz2.open(path, "rb") as handle:
                return handle.read(size)
        if raw[:6] == b"\xfd7zXZ\x00":
            with lzma.open(path, "rb") as handle:
                return handle.read(size)
    except (OSError, EOFError, lzma.LZMAError, zlib.error, ValueError):     # zlib.error: a corrupt deflate stream
        return b""
    return _raw_head(path, size)


def _text(head: bytes) -> str:
    return head.decode("latin-1", errors="replace")


def _first_line(head: bytes) -> str:
    for line in _text(head).splitlines():
        if line.strip():
            return line
    return ""


def _is_sequence(head: bytes) -> bool:
    line = _first_line(head)
    return line.startswith(">") or line.startswith("@")


def _is_sam(head: bytes) -> bool:
    line = _first_line(head)
    if re.match(r"@(HD|SQ|RG|PG|CO)\t", line):
        return True
    fields = line.split("\t")
    return len(fields) >= 11 and fields[1].isdigit() and fields[3].isdigit()


def _is_features(head: bytes) -> bool:
    checked = 0
    for line in _text(head).splitlines()[:50]:
        if not line.strip() or line.startswith(("#", "track", "browser")):
            continue
        fields = line.split("\t")
        if len(fields) >= 9 and fields[3].strip().isdigit() and fields[4].strip().isdigit():
            checked += 1                                   # GFF / GTF
        elif len(fields) >= 3 and fields[1].strip().isdigit() and fields[2].strip().isdigit():
            checked += 1                                   # BED
        else:
            return False
        if checked >= 3:
            break
    return checked > 0


def _is_pdb(head: bytes) -> bool:
    lines = [line for line in _text(head).splitlines()[:40] if line.strip()]
    return bool(lines) and sum(line[:6].ljust(6) in PDB_RECORDS for line in lines) >= max(1, len(lines) // 2)


def _is_cif(head: bytes) -> bool:
    text = _text(head)
    return bool(re.search(r"^data_", text, re.MULTILINE)) and ("_atom_site" in text or "_entry.id" in text
                                                                or "_cell." in text or "_struct." in text)


def is_fits_head(head: bytes) -> bool:
    return head[:9] == b"SIMPLE  =" or head[:9] == b"XTENSION="


def is_opus_file(path: Path) -> bool:
    return _raw_head(path, 4) == OPUS_MAGIC


def _numeric_rows(text: str) -> list[tuple[float, float]]:
    rows: list[tuple[float, float]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] in "#%;":
            continue
        fields = [f for f in re.split(r"[,;\t ]+", line) if f]
        if len(fields) != 2:
            if rows:
                return []                               # a later line with other columns: not a spectrum
            continue                                     # header lines
        try:
            rows.append((float(fields[0]), float(fields[1])))
        except ValueError:
            if rows:
                return []
    return rows


def _tail(path: Path, size: int) -> bytes:
    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            end = handle.tell()
            handle.seek(max(0, end - size))
            data = handle.read(size)
            return data if end <= size else data[data.find(b"\n") + 1:]      # the first, cut, line left out
    except OSError:
        return b""


def _table_rows(data: bytes) -> list[tuple[float, float]]:
    text = _text(data)
    if ";" in text and "," in text:                       # "1234,5;0,123": decimal commas
        text = text.replace(",", ".")
    return _numeric_rows(text)


def is_spectrum_table(path: Path) -> bool:
    """
    Two numeric columns, the first monotonic through the mid-infrared with a near-constant step: the first and the
    last SPECTRUM_TABLE_BYTES of the file are read (the start and the end of the x range), never the whole file.
    """
    head = _raw_head(path, SPECTRUM_TABLE_BYTES)
    if len(head) == SPECTRUM_TABLE_BYTES:
        head = head[:head.rfind(b"\n") + 1]              # the last, possibly cut, line is left out
    rows = _table_rows(head)
    if len(rows) < 50:
        return False
    tail_rows = _table_rows(_tail(path, SPECTRUM_TABLE_BYTES)) if len(head) >= SPECTRUM_TABLE_BYTES - 200 else []
    xs = [r[0] for r in rows]
    steps = [b - a for a, b in zip(xs, xs[1:])]
    if not (all(s > 0 for s in steps) or all(s < 0 for s in steps)):
        return False
    every = xs + [r[0] for r in tail_rows]
    low, high = min(every), max(every)
    if low < 200 or high > 8000 or min(high, 4000) - max(low, 400) < 800:
        return False
    sizes = sorted(abs(s) for s in steps)
    median = sizes[len(sizes) // 2]
    return 0 < median <= 50 and sizes[-1] <= median * 5     # sampled on a grid (a spectrum), not arbitrary data


def _is_jcamp(head: bytes) -> bool:
    text = _text(head[:4096]).upper()
    return "##TITLE=" in text or "##JCAMP" in text


def genomics_kind(path: Path | str) -> str | None:
    """The genomics format of a file (bbi, twobit, coverage, gfa, hmm, hmmer_table, multiqc, blast) or None."""
    from engine.domains.science.bioinformatics.formats.genomics import BBI_SUFFIXES, kind_of

    path = Path(path)
    suffix, codec = plain_suffixes(path)
    if codec and (suffix in BBI_SUFFIXES or suffix == ".2bit"):
        return None
    head = _raw_head(path, 4) if suffix in BBI_SUFFIXES or suffix == ".2bit" else decompressed_head(path)
    return kind_of(path, suffix, head)


def science_family(path: Path | str) -> str | None:
    """The family of a scientific file (see the module docstring), or None."""
    path = Path(path)
    try:
        if not path.is_file():
            return None
    except OSError:
        return None
    suffix, codec = plain_suffixes(path)
    if path.name == "1r":                      # Bruker TopSpin processed spectrum: its procs file sits next to it
        return "instrument" if (path.parent / "procs").is_file() else None
    if path.name == "fid":                     # a raw Bruker FID: its acqus file sits next to it
        return "instrument" if (path.parent / "acqus").is_file() else None
    if suffix in SEQUENCE_SUFFIXES:
        return "sequence" if _is_sequence(decompressed_head(path)) else None
    if suffix == ".sam" and not codec:
        return "alignment" if _is_sam(_raw_head(path, HEAD_BYTES)) else None
    if suffix == ".bam" and not codec:
        return "alignment" if decompressed_head(path, 4) == b"BAM\x01" else None
    if suffix == ".cram" and not codec:
        return "alignment" if _raw_head(path, 4) == b"CRAM" else None
    if suffix == ".vcf":
        return "variants" if decompressed_head(path, 64).startswith(b"##fileformat=VCF") else None
    if suffix == ".bcf" and not codec:
        return "variants" if decompressed_head(path, 4)[:3] == b"BCF" else None
    if suffix in FEATURE_SUFFIXES:
        return "features" if _is_features(decompressed_head(path)) else None
    if suffix in (".h5ad", ".loom") and not codec:
        return "singlecell" if _raw_head(path, 8) == b"\x89HDF\r\n\x1a\n" else None
    if suffix == ".mtx":
        return "singlecell" if decompressed_head(path, 64).startswith(b"%%MatrixMarket") else None
    if suffix in STRUCTURE_SUFFIXES:
        head = decompressed_head(path)
        if suffix in (".pdb", ".ent"):
            return "structure" if _is_pdb(head) else None
        return "structure" if _is_cif(head) else None
    if suffix in FITS_SUFFIXES:
        return "fits" if is_fits_head(decompressed_head(path, 80)) else None
    if genomics_kind(path) is not None:
        return "genomics"
    if codec:
        return None
    if suffix in INSTRUMENT_SUFFIXES:
        from engine.formats.scientific_files.instruments import instrument_kind
        return "instrument" if instrument_kind(path, _raw_head(path, 4096)) else None
    if suffix in JCAMP_SUFFIXES:
        return "spectrum" if _is_jcamp(_raw_head(path, 4096)) else None
    if suffix == ".spa":
        return "spectrum" if _raw_head(path, 18) == b"Spectral Data File" else None
    if suffix == ".spc":
        head = _raw_head(path, 2)
        return "spectrum" if len(head) == 2 and head[1] in (0x4B, 0x4C, 0x4D) else None
    if re.fullmatch(r"\.\d{1,4}", suffix):
        return "spectrum" if is_opus_file(path) else None
    if suffix in SLIDE_SUFFIXES:
        return "slide"
    if suffix in TIFF_SUFFIXES:
        from engine.formats.scientific_files.slides import is_pyramidal_tiff

        return "slide" if is_pyramidal_tiff(path) else None
    if suffix in SPECTRUM_TABLE_SUFFIXES:
        return "spectrum" if is_spectrum_table(path) else None
    return None


def is_science_file(path: Path | str) -> bool:
    return science_family(path) is not None
