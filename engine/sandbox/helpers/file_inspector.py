"""
Helper run in the agent's Python environment (not in the engine).

Recognises the format of a file and prints a readable summary of it:
structure, variables, sizes, first lines/records. It covers:

  archives       zip, rar, 7z, tar(.gz/.bz2/.xz/.zst), gz, bz2, xz, zst (list of the content)
  MATLAB         .mat (v4-v7 with scipy, v7.3 HDF5 with h5py: structs, cells, classes)   } pylib/carlegid_data.py,
  R              .rds, .rdata/.rda (pyreadr; Rscript in the sandbox for other R objects)  } also importable from
  SPSS           .sav/.zsav (pyreadstat or a pure-Python reader), .por (pyreadstat or R) } run_python as
  Stata / SAS    .dta (pandas), .sas7bdat / .xpt (pandas)                                } carlegid_data.load()
  Parquet/Arrow  .parquet .pq .feather .arrow .arrows .ipc (pyarrow: schema, footer statistics)  } pylib/
  NetCDF         .nc .nc3 .nc4 .cdf .netcdf (NetCDF 3 with scipy, NetCDF 4 with h5py)              } carlegid_arrays.py
  HDF5           .h5, .hdf5, .he5, .hdf, .loom (groups, datasets, attributes, samples)             } via carlegid_data
  AnnData        .h5ad (cells x genes, obs/var, layers, obsm)
  sequences      FASTA/FASTQ (also .gz): count, lengths, first records
  alignments     BAM/SAM/CRAM (header, sample read count)
  variants       VCF/BCF (also .gz): samples, first records
  annotations    GTF/GFF/BED (also .gz): first lines, columns
  10x            .mtx (Matrix Market) size and density
  tables         csv/tsv (also .gz), xlsx/xls/ods
  NumPy          .npy, .npz (never unpickled: object arrays are refused)
  text           any other text file (first lines)

Usage:
    python file_inspector.py <path> [max_lines]
"""

import bz2
import gzip
import lzma
import os
import sys
import tarfile
import zipfile

MAX_ITEMS = 40
# Read through carlegid_data (pylib/carlegid_arrays.py): the same text as carlegid_data.describe(path)
ARRAY_FILE_SUFFIXES = {".parquet", ".pq", ".feather", ".arrow", ".arrows", ".ipc", ".nc", ".nc3", ".nc4", ".cdf",
                       ".netcdf", ".h5", ".hdf5", ".he5", ".hdf", ".loom"}
PYLIB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pylib")


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------

def human_size(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} PB"


def full_suffix(path: str) -> str:
    """Lower-case 'compound' extension, e.g. '.fastq.gz', '.tar.zst'."""
    name = os.path.basename(path).lower()
    parts = name.split(".")
    if len(parts) >= 3 and parts[-1] in {"gz", "bz2", "xz", "zst", "bgz"}:
        return "." + ".".join(parts[-2:])
    return "." + parts[-1] if len(parts) > 1 else ""


def open_text(path: str):
    """Opens a text file, compressed or not."""
    lower = path.lower()
    if lower.endswith((".gz", ".bgz")):
        return gzip.open(path, "rt", errors="replace")
    if lower.endswith(".bz2"):
        return bz2.open(path, "rt", errors="replace")
    if lower.endswith(".xz"):
        return lzma.open(path, "rt", errors="replace")
    if lower.endswith(".zst"):
        import io

        import zstandard
        return io.TextIOWrapper(zstandard.ZstdDecompressor().stream_reader(open(path, "rb")), errors="replace")
    return open(path, "r", errors="replace")


def looks_binary(path: str) -> bool:
    """True when the first bytes hold a NUL byte (text files never do; read decompressed for .gz/.bz2/.xz)."""
    try:
        with open_text(path) as handle:
            sample = handle.buffer.read(8192) if hasattr(handle, "buffer") else b""
    except (OSError, EOFError, ValueError):
        return True
    return b"\0" in sample


def head_lines(path: str, count: int) -> list[str]:
    lines = []
    with open_text(path) as handle:
        for line in handle:
            lines.append(line.rstrip("\n"))
            if len(lines) >= count:
                break
    return lines


# ---------------------------------------------------------------------------
# Archives
# ---------------------------------------------------------------------------

def inspect_archive(path: str, suffix: str) -> str:
    entries: list[tuple[str, int]] = []
    if suffix == ".zip" or zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            entries = [(i.filename, i.file_size) for i in archive.infolist()]
    elif suffix == ".rar":
        import rarfile
        with rarfile.RarFile(path) as archive:
            entries = [(i.filename, i.file_size) for i in archive.infolist()]
    elif suffix == ".7z":
        import py7zr
        with py7zr.SevenZipFile(path) as archive:
            entries = [(i.filename, i.uncompressed or 0) for i in archive.list()]
    elif ".tar" in suffix or suffix in {".tgz", ".tbz2", ".txz"} or tarfile.is_tarfile(path):
        if suffix.endswith(".zst"):
            return "tar.zst archive: use extract_archive to extract it and then inspect the files."
        with tarfile.open(path) as archive:
            entries = [(m.name, m.size) for m in archive.getmembers()]
    else:
        return ""
    total = sum(size for _, size in entries)
    listing = "\n".join(f"  {name}  ({human_size(size)})" for name, size in entries[:MAX_ITEMS * 2])
    more = f"\n  ... and {len(entries) - MAX_ITEMS * 2} more items" if len(entries) > MAX_ITEMS * 2 else ""
    return f"ARCHIVE with {len(entries)} items, {human_size(total)} uncompressed:\n{listing}{more}\n(use extract_archive to extract it)"


# ---------------------------------------------------------------------------
# Scientific formats
# ---------------------------------------------------------------------------

def describe_array(value) -> str:
    import numpy as np
    if isinstance(value, np.ndarray):
        preview = np.array2string(value.ravel()[:8], precision=4, threshold=8)
        return f"array {value.dtype} shape={value.shape} sample={preview}"
    return f"{type(value).__name__}: {str(value)[:120]}"


def inspect_data_file(path: str) -> str:
    """MATLAB, R, SPSS, Stata and SAS files: the description of carlegid_data (the module run_python can import)."""
    if PYLIB_DIR not in sys.path:
        sys.path.insert(0, PYLIB_DIR)
    import carlegid_data
    return carlegid_data.describe(path)


def inspect_anndata(path: str) -> str:
    import anndata
    adata = anndata.read_h5ad(path, backed="r")
    text = (f"AnnData: {adata.n_obs} observations (cells) x {adata.n_vars} variables (genes)\n"
            f"obs (columns): {list(adata.obs.columns)[:30]}\nvar (columns): {list(adata.var.columns)[:30]}\n"
            f"layers: {list(adata.layers.keys())}\nobsm: {list(adata.obsm.keys())}\nuns: {list(adata.uns.keys())[:20]}\n"
            f"First observations:\n{adata.obs.head(5).to_string()}")
    adata.file.close()
    return text


def inspect_sequences(path: str, fmt: str) -> str:
    from Bio import SeqIO
    count, lengths, previews = 0, [], []
    with open_text(path) as handle:
        for record in SeqIO.parse(handle, fmt):
            count += 1
            lengths.append(len(record.seq))
            if len(previews) < 5:
                previews.append(f"  >{record.id} len={len(record.seq)} {str(record.seq)[:60]}...")
            if count >= 200000:
                break
    stats = f"min={min(lengths)} max={max(lengths)} mean={sum(lengths) / len(lengths):.1f}" if lengths else ""
    capped = " (count stopped at 200000)" if count >= 200000 else ""
    return f"{fmt.upper()}: {count} sequences{capped}, lengths {stats}\n" + "\n".join(previews)


def inspect_alignment(path: str) -> str:
    import pysam
    mode = "rb" if path.lower().endswith(".bam") else ("rc" if path.lower().endswith(".cram") else "r")
    with pysam.AlignmentFile(path, mode, check_sq=False) as handle:
        references = list(zip(handle.references, handle.lengths))[:20]
        reads = []
        for index, read in enumerate(handle):
            if index >= 5:
                break
            reads.append(f"  {read.query_name} {read.reference_name}:{read.reference_start} MAPQ={read.mapping_quality} CIGAR={read.cigarstring}")
    return f"Alignment ({mode}), references: {references}\nFirst reads:\n" + "\n".join(reads)


def inspect_vcf(path: str, max_lines: int) -> str:
    header, records = [], []
    with open_text(path) as handle:
        for line in handle:
            if line.startswith("##"):
                continue
            if line.startswith("#"):
                header = line.strip("#\n").split("\t")
                continue
            records.append(line.rstrip("\n")[:300])
            if len(records) >= max_lines:
                break
    samples = header[9:] if len(header) > 9 else []
    return f"VCF: {len(samples)} samples {samples[:20]}\nColumns: {header[:9]}\nFirst records:\n" + "\n".join(records)


def inspect_mtx(path: str) -> str:
    with open_text(path) as handle:
        for line in handle:
            if not line.startswith("%"):
                rows, cols, nonzero = map(int, line.split()[:3])
                density = nonzero / (rows * cols) if rows and cols else 0
                return f"Matrix Market: {rows} x {cols}, {nonzero} non-zero values (density {density:.4%})"
    return "Matrix Market without a header"


def inspect_table(path: str, suffix: str) -> str:
    import pandas as pd
    if suffix in {".xlsx", ".xls", ".ods", ".xlsm"}:
        sheets = pd.read_excel(path, sheet_name=None, nrows=200)
        return "\n\n".join(f"Sheet '{name}': columns {list(df.columns)}\n{df.head(10).to_string()}" for name, df in list(sheets.items())[:8])
    else:
        separator = "\t" if ".tsv" in suffix or ".tab" in suffix else None
        frame = pd.read_csv(path, sep=separator, engine="python", nrows=5000)
    return (f"Table: {frame.shape[0]} rows (read) x {frame.shape[1]} columns\nTypes:\n{frame.dtypes.to_string()}\n\n"
            f"First rows:\n{frame.head(10).to_string()}")


def inspect_numpy(path: str, suffix: str) -> str:
    import numpy as np
    if suffix == ".npz":
        with np.load(path, allow_pickle=False) as data:
            return "NPZ:\n" + "\n".join(f"  {k}: {describe_array(data[k])}" for k in list(data.keys())[:MAX_ITEMS])
    return "NPY: " + describe_array(np.load(path, allow_pickle=False, mmap_mode="r"))


# ---------------------------------------------------------------------------
# Dispatch by format
# ---------------------------------------------------------------------------

def inspect(path: str, max_lines: int = 30) -> str:
    if not os.path.isfile(path):
        return f"File not found: {path}"
    suffix = full_suffix(path)
    base = suffix.replace(".gz", "").replace(".bgz", "").replace(".bz2", "").replace(".xz", "").replace(".zst", "") or suffix
    header = f"File: {path}\nSize: {human_size(os.path.getsize(path))}\n\n"

    archive_suffixes = {".zip", ".rar", ".7z", ".tar", ".tgz", ".tbz2", ".txz", ".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst"}
    if suffix in archive_suffixes:
        return header + inspect_archive(path, suffix)
    if suffix in {".mat", ".rds", ".rdata", ".rda", ".sav", ".zsav", ".por", ".dta", ".sas7bdat", ".xpt"}:
        return header + inspect_data_file(path)
    if base == ".h5ad":
        return header + inspect_anndata(path)
    if suffix in ARRAY_FILE_SUFFIXES:
        # Parquet / Feather / Arrow, NetCDF, HDF5: carlegid_data (the text carlegid_data.describe(path) returns)
        return header + inspect_data_file(path)
    if base in {".fa", ".fasta", ".fna", ".faa", ".ffn", ".frn"}:
        return header + inspect_sequences(path, "fasta")
    if base in {".fq", ".fastq"}:
        return header + inspect_sequences(path, "fastq")
    if base in {".bam", ".sam", ".cram"}:
        return header + inspect_alignment(path)
    if base in {".vcf", ".bcf"}:
        return header + inspect_vcf(path, max_lines)
    if base == ".mtx":
        return header + inspect_mtx(path)
    if base in {".csv", ".tsv", ".tab", ".xlsx", ".xls", ".ods", ".xlsm"}:
        return header + inspect_table(path, base)
    if base in {".npy", ".npz"}:
        return header + inspect_numpy(path, base)
    # Any other file (compressed text, GTF/GFF/BED, logs...): its first lines, unless it is binary. Text is read with
    # errors="replace", so a binary file would never fail to decode: it is recognised by its NUL bytes instead.
    if looks_binary(path):
        return header + "Binary file of an unrecognised format."
    return header + "First lines:\n" + "\n".join(head_lines(path, max_lines))


if __name__ == "__main__":
    try:
        print(inspect(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 30))
    except Exception as exc:  # the engine receives a readable message instead of the traceback
        print(f"Cannot read the file: {type(exc).__name__}: {exc}")
        sys.exit(1)
