"""
Small synthetic scientific files for the tests of engine/formats/scientific_files (written in the test's temporary folder, nothing
downloaded): sequences, alignments (SAM, BAM, CRAM header), variants (VCF, BCF), features, single-cell matrices,
structures, FITS, infrared spectra. Slides are written in test_sciformats_I78_slides.py with tifffile.
"""

from __future__ import annotations

import gzip
import re
import struct
from pathlib import Path

import numpy as np

SAM_HEADER = ("@HD\tVN:1.6\tSO:coordinate\n@SQ\tSN:chr1\tLN:1000\n@SQ\tSN:chr2\tLN:500\n"
              "@RG\tID:rg1\tSM:sampleA\tPL:ILLUMINA\n@PG\tID:bwa\tPN:bwa\tVN:0.7.17\n")
SAM_READS = [("r1", 99, "chr1", 10, 60, "4M", "ACGT"), ("r2", 147, "chr1", 50, 40, "4M", "GGCC"),
             ("r3", 4, "*", 0, 0, "*", "TTTT"), ("r4", 1024 + 1, "chr2", 5, 30, "2M1I1M", "ACGA")]


def write_fasta(path: Path) -> Path:
    path.write_text(">s1 first\nACGTGGCCNN\nACGT\n>s2\nGGGG\n>s3\nATATATATAT\n")
    return path


def write_fastq(path: Path, reads: int = 500, seed: int = 1) -> Path:
    rng = np.random.default_rng(seed)
    bases = np.frombuffer(b"ACGT", dtype=np.uint8)[rng.integers(0, 4, (reads, 100))]
    qualities = (33 + rng.integers(20, 41, (reads, 100))).astype(np.uint8)
    records = [b"@read%d\n%s\n+\n%s\n" % (i, bases[i].tobytes(), qualities[i].tobytes()) for i in range(reads)]
    data = b"".join(records)
    path.write_bytes(gzip.compress(data) if path.name.endswith(".gz") else data)
    return path


def write_sam(path: Path) -> Path:
    lines = [SAM_HEADER.rstrip("\n")]
    for name, flag, ref, pos, mapq, cigar, seq in SAM_READS:
        lines.append(f"{name}\t{flag}\t{ref}\t{pos}\t{mapq}\t{cigar}\t*\t0\t0\t{seq}\t{'I' * len(seq)}")
    path.write_text("\n".join(lines) + "\n")
    return path


def _cigar(text: str) -> list[int]:
    return [(int(n) << 4) | "MIDNSHP=X".index(op) for n, op in re.findall(r"(\d+)([MIDNSHP=X])", text)]


def write_bam(path: Path) -> Path:
    refs = [("chr1", 1000), ("chr2", 500)]
    out = bytearray(b"BAM\x01")
    text = SAM_HEADER.encode()
    out += struct.pack("<i", len(text)) + text + struct.pack("<i", len(refs))
    for name, length in refs:
        out += struct.pack("<i", len(name) + 1) + name.encode() + b"\x00" + struct.pack("<i", length)
    ids = {"chr1": 0, "chr2": 1, "*": -1}
    codes = "=ACMGRSVTWYHKDBN"
    for name, flag, ref, pos, mapq, cigar, seq in SAM_READS:
        ops = _cigar(cigar) if cigar != "*" else []
        read_name = name.encode() + b"\x00"
        packed = bytearray()
        for i in range(0, len(seq), 2):
            low = codes.index(seq[i + 1]) if i + 1 < len(seq) else 0
            packed.append((codes.index(seq[i]) << 4) | low)
        body = struct.pack("<iiBBHHHiiii", ids[ref], pos - 1, len(read_name), mapq, 0, len(ops), flag, len(seq),
                           -1, -1, 0)
        body += read_name + b"".join(struct.pack("<I", op) for op in ops) + bytes(packed) + bytes([30] * len(seq))
        out += struct.pack("<i", len(body)) + body
    path.write_bytes(gzip.compress(bytes(out)))
    return path


def _itf8(value: int) -> bytes:
    if value < 0x80:
        return bytes([value])
    if value < 0x4000:
        return bytes([0x80 | (value >> 8), value & 0xFF])
    return bytes([0xC0 | (value >> 16), (value >> 8) & 0xFF, value & 0xFF])


def write_cram(path: Path) -> Path:
    """A CRAM 3.0 file definition and a first container holding only the raw SAM header block."""
    text = SAM_HEADER.encode()
    payload = struct.pack("<i", len(text)) + text
    block = bytes([0, 0]) + _itf8(0) + _itf8(len(payload)) + _itf8(len(payload)) + payload + b"\x00" * 4
    header = b"".join(_itf8(v) for v in (0, 0, 0, 0, 0, 0, 1, 0)) + b"\x00" * 4
    data = b"CRAM" + bytes([3, 0]) + b"file-id".ljust(20, b"\x00") + struct.pack("<i", len(block)) + header + block
    path.write_bytes(data)
    return path


VCF_TEXT = """##fileformat=VCFv4.2
##source=testcaller
##reference=GRCh38
##contig=<ID=chr1,length=1000>
##contig=<ID=chr2,length=500>
##INFO=<ID=DP,Number=1,Type=Integer,Description="Depth">
##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">
##FILTER=<ID=q10,Description="Low quality">
#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\tS2
chr1\t10\t.\tA\tG\t50\tPASS\tDP=10\tGT\t0/1\t1/1
chr1\t20\t.\tC\tA\t50\tPASS\tDP=10\tGT\t0/1\t0/0
chr1\t30\t.\tAT\tA\t50\tq10\tDP=5\tGT\t0/1\t0/0
chr2\t40\t.\tG\tGTT,C\t50\tPASS\tDP=8\tGT\t1/2\t0/1
chr2\t60\t.\tN\t<DEL>\t50\tPASS\tDP=8\tGT\t0/1\t0/1
"""


def write_vcf(path: Path) -> Path:
    data = VCF_TEXT.encode()
    path.write_bytes(gzip.compress(data) if path.name.endswith(".gz") else data)
    return path


def _typed_string(text: str) -> bytes:
    data = text.encode()
    if len(data) < 15:
        return bytes([(len(data) << 4) | 7]) + data
    return bytes([(15 << 4) | 7, 0x11, len(data)]) + data


def write_bcf(path: Path) -> Path:
    header = VCF_TEXT.split("chr1\t10")[0]
    header = header.replace("length=1000>", "length=1000,IDX=0>").replace("length=500>", "length=500,IDX=1>")
    text = header.encode() + b"\x00"
    out = bytearray(b"BCF\x02\x02") + struct.pack("<I", len(text)) + text
    for chrom, pos, alleles, passed in ((0, 10, ["A", "G"], True), (0, 30, ["AT", "A"], False),
                                        (1, 40, ["G", "GTT", "C"], True)):
        shared = struct.pack("<iiif", chrom, pos - 1, len(alleles[0]), 50.0)
        shared += struct.pack("<I", len(alleles) << 16) + struct.pack("<I", 2)
        shared += _typed_string(".") + b"".join(_typed_string(a) for a in alleles)
        shared += bytes([(1 << 4) | 1, 0 if passed else 1])
        out += struct.pack("<II", len(shared), 0) + shared
    path.write_bytes(gzip.compress(bytes(out)))
    return path


def write_bed(path: Path) -> Path:
    path.write_text("track name=test\nchr1\t0\t100\tf1\t0\t+\nchr1\t200\t300\tf2\t0\t-\nchr2\t5\t50\tf3\t0\t+\n")
    return path


def write_gtf(path: Path) -> Path:
    rows = [("chr1", "gene", 1, 1000, "+", 'gene_id "G1"; gene_name "A";'),
            ("chr1", "transcript", 1, 1000, "+", 'gene_id "G1"; transcript_id "T1";'),
            ("chr1", "exon", 1, 200, "+", 'gene_id "G1"; transcript_id "T1";'),
            ("chr2", "gene", 10, 90, "-", 'gene_id "G2";')]
    path.write_text("".join(f"{c}\tsrc\t{t}\t{s}\t{e}\t.\t{st}\t.\t{a}\n" for c, t, s, e, st, a in rows))
    return path


def write_h5ad(path: Path) -> Path:
    import h5py

    with h5py.File(path, "w") as root:
        root.attrs["encoding-type"] = "anndata"
        root.attrs["encoding-version"] = "0.1.0"
        root.create_dataset("X", data=np.arange(12, dtype=np.float32).reshape(4, 3))
        obs = root.create_group("obs")
        obs.attrs["_index"] = "_index"
        obs.attrs["column-order"] = np.array(["cell_type", "n_genes"], dtype=h5py.string_dtype())
        obs.create_dataset("_index", data=np.array([b"c1", b"c2", b"c3", b"c4"]))
        cell_type = obs.create_group("cell_type")
        cell_type.attrs["encoding-type"] = "categorical"
        cell_type.create_dataset("categories", data=np.array([b"T cell", b"B cell"]))
        cell_type.create_dataset("codes", data=np.array([0, 1, 0, 1], dtype=np.int8))
        obs.create_dataset("n_genes", data=np.array([10, 20, 30, 40]))
        var = root.create_group("var")
        var.attrs["_index"] = "_index"
        var.attrs["column-order"] = np.array([], dtype=h5py.string_dtype())
        var.create_dataset("_index", data=np.array([b"GeneA", b"GeneB", b"GeneC"]))
        root.create_group("layers").create_dataset("counts", data=np.ones((4, 3)))
        root.create_group("obsm").create_dataset("X_umap", data=np.zeros((4, 2)))
        root.create_group("uns").create_group("neighbors")
    return path


def write_loom(path: Path) -> Path:
    import h5py

    with h5py.File(path, "w") as root:
        root.create_dataset("matrix", data=np.zeros((5, 7), dtype=np.float32))
        root.create_group("row_attrs").create_dataset("Gene", data=np.array([b"g%d" % i for i in range(5)]))
        root.create_group("col_attrs").create_dataset("CellID", data=np.array([b"c%d" % i for i in range(7)]))
        root.create_group("layers")
    return path


def write_mtx(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "matrix.mtx").write_text("%%MatrixMarket matrix coordinate integer general\n%comment\n3 4 2\n1 1 5\n3 4 2\n")
    (folder / "barcodes.tsv").write_text("AAAC-1\nAAAG-1\nAAAT-1\nAACC-1\n")
    (folder / "features.tsv.gz").write_bytes(gzip.compress(
        b"ENSG1\tGeneA\tGene Expression\nENSG2\tGeneB\tGene Expression\nAB1\tCD3\tAntibody Capture\n"))
    return folder / "matrix.mtx"


PDB_TEXT = """HEADER    HYDROLASE                               01-JAN-00   1ABC
TITLE     A TEST PROTEIN
EXPDTA    X-RAY DIFFRACTION
REMARK   2 RESOLUTION.    1.80 ANGSTROMS.
HETNAM     ATP ADENOSINE-5'-TRIPHOSPHATE
ATOM      1  N   MET A   1      11.104  13.207   2.100  1.00 20.00           N
ATOM      2  CA  MET A   1      12.104  13.207   2.100  1.00 20.00           C
ATOM      3  CA  GLY A   2      13.104  13.207   2.100  1.00 20.00           C
ATOM      4  CA  LYS B   1      14.104  13.207   2.100  1.00 20.00           C
HETATM    5  PG  ATP A 101      15.104  13.207   2.100  1.00 20.00           P
HETATM    6  O   HOH A 201      16.104  13.207   2.100  1.00 20.00           O
HETATM    7  O   HOH A 202      17.104  13.207   2.100  1.00 20.00           O
HETATM    8 MG    MG A 301      18.104  13.207   2.100  1.00 20.00          MG
END
"""

CIF_TEXT = """data_9XYZ
#
_entry.id 9XYZ
_struct.title 'Cryo-EM structure of a test complex'
_exptl.method 'ELECTRON MICROSCOPY'
_em_3d_reconstruction.resolution 3.2
#
loop_
_atom_site.group_PDB
_atom_site.id
_atom_site.label_atom_id
_atom_site.label_comp_id
_atom_site.auth_asym_id
_atom_site.auth_seq_id
_atom_site.pdbx_PDB_model_num
ATOM 1 N ALA A 1 1
ATOM 2 CA ALA A 1 1
ATOM 3 CA TRP A 2 1
ATOM 4 "C1'" DA C 1 1
HETATM 5 C1 NAG A 500 1
HETATM 6 O HOH A 600 1
#
"""


def write_pdb(path: Path) -> Path:
    path.write_text(PDB_TEXT)
    return path


def write_cif(path: Path) -> Path:
    path.write_text(CIF_TEXT)
    return path


def fits_cards(cards: list[tuple[str, object]]) -> bytes:
    lines = []
    for key, value in cards:
        if isinstance(value, bool):
            text = f"{'T' if value else 'F':>20}"
        elif isinstance(value, str):
            text = f"'{value:<8}'"
        else:
            text = f"{value:>20}"
        lines.append(f"{key:<8}= {text}".ljust(80))
    lines.append("END".ljust(80))
    data = "".join(lines).encode("ascii")
    return data + b" " * (-len(data) % 2880)


def fits_pad(data: bytes) -> bytes:
    return data + b"\x00" * (-len(data) % 2880)


def write_fits(path: Path) -> Path:
    """Primary 2-D int16 image with a celestial WCS and a binary-table spectrum extension."""
    yy, xx = np.mgrid[0:64, 0:80]
    image = (100 + 50 * np.exp(-((xx - 40) ** 2 + (yy - 30) ** 2) / 50)).astype(">i2")
    primary = fits_cards([("SIMPLE", True), ("BITPIX", 16), ("NAXIS", 2), ("NAXIS1", 80), ("NAXIS2", 64),
                          ("OBJECT", "M42"), ("TELESCOP", "TESTSCOPE"), ("INSTRUME", "CAM1"),
                          ("DATE-OBS", "2026-01-02"), ("EXPTIME", 30.0), ("FILTER", "R"), ("CTYPE1", "RA---TAN"),
                          ("CTYPE2", "DEC--TAN"), ("CRVAL1", 83.8), ("CRVAL2", -5.4), ("EXTEND", True)])
    primary += fits_pad(image.tobytes())
    wave = np.linspace(4000, 7000, 50).astype(">f4")
    rows = np.empty(50, dtype=[("WAVELENGTH", ">f4"), ("FLUX", ">f4")])
    rows["WAVELENGTH"], rows["FLUX"] = wave, (1 + np.exp(-((wave - 6563) ** 2) / 200)).astype(">f4")
    table = fits_cards([("XTENSION", "BINTABLE"), ("BITPIX", 8), ("NAXIS", 2), ("NAXIS1", 8), ("NAXIS2", 50),
                        ("PCOUNT", 0), ("GCOUNT", 1), ("TFIELDS", 2), ("TTYPE1", "WAVELENGTH"), ("TFORM1", "E"),
                        ("TUNIT1", "Angstrom"), ("TTYPE2", "FLUX"), ("TFORM2", "E"), ("TUNIT2", "erg/s/cm2/A"),
                        ("EXTNAME", "SPECTRUM")]) + fits_pad(rows.tobytes())
    path.write_bytes(primary + table)
    return path


def write_fits_1d(path: Path) -> Path:
    flux = (1 + np.exp(-((np.arange(200) - 120) ** 2) / 20)).astype(">f4")
    path.write_bytes(fits_cards([("SIMPLE", True), ("BITPIX", -32), ("NAXIS", 1), ("NAXIS1", 200),
                                 ("CRVAL1", 5000.0), ("CDELT1", 2.0), ("CRPIX1", 1.0), ("CTYPE1", "WAVE"),
                                 ("CUNIT1", "Angstrom"), ("OBJECT", "STAR")]) + fits_pad(flux.tobytes()))
    return path


def synthetic_ir(points: int = 1800) -> tuple[np.ndarray, np.ndarray]:
    """Absorbance with bands at 2920 (C-H), 1715 (C=O) and 1050 (C-O) cm-1, x decreasing as instruments write it."""
    x = np.linspace(4000, 400, points)
    y = 0.02 + 0.8 * np.exp(-((x - 1715) / 12) ** 2) + 0.5 * np.exp(-((x - 2920) / 15) ** 2) \
        + 0.4 * np.exp(-((x - 1050) / 20) ** 2)
    return x, y


def jcamp_affn(path: Path, x: np.ndarray, y: np.ndarray, yunits: str = "ABSORBANCE") -> Path:
    lines = ["##TITLE=test sample", "##JCAMP-DX=4.24", "##DATA TYPE=INFRARED SPECTRUM", "##XUNITS=1/CM",
             f"##YUNITS={yunits}", "##RESOLUTION=4", f"##FIRSTX={x[0]}", f"##LASTX={x[-1]}", f"##NPOINTS={x.size}",
             "##XFACTOR=1", "##YFACTOR=0.0001", "##XYDATA=(X++(Y..Y))"]
    step = (x[-1] - x[0]) / (x.size - 1)
    for start in range(0, x.size, 8):
        values = " ".join(str(int(round(v / 0.0001))) for v in y[start:start + 8])
        lines.append(f"{x[0] + start * step:.4f} {values}")
    lines.append("##END=")
    path.write_text("\n".join(lines) + "\n")
    return path


def write_spa(path: Path, x: np.ndarray, y: np.ndarray, y_code: int = 17) -> Path:
    """A minimal OMNIC .spa: the directory (key 2 data header, key 3 intensities) and the float32 values."""
    data = bytearray(b"Spectral Data File".ljust(30, b"\x00"))
    data += b"OMNIC test spectrum".ljust(256, b"\x00")
    data = data.ljust(304, b"\x00")
    header_at, intensity_at = 512, 1024
    data += bytes([2, 0]) + struct.pack("<I", header_at) + struct.pack("<I", 64) + b"\x00" * 6
    data += bytes([3, 0]) + struct.pack("<II", intensity_at, 4 * y.size) + b"\x00" * 6
    data += bytes([1, 0]) + b"\x00" * 14
    data = data.ljust(header_at, b"\x00")
    header = bytearray(64)
    struct.pack_into("<I", header, 4, y.size)
    header[8], header[12] = 1, y_code
    struct.pack_into("<ff", header, 16, float(x[0]), float(x[-1]))
    data = (data + header).ljust(intensity_at, b"\x00") + np.asarray(y, dtype="<f4").tobytes()
    path.write_bytes(bytes(data))
    return path


def write_spc(path: Path, x: np.ndarray, y: np.ndarray) -> Path:
    """A new-format (0x4B) single .spc with float32 Y (exponent -128), evenly spaced x, y as absorbance."""
    header = bytearray(512)
    header[1] = 0x4B
    struct.pack_into("b", header, 3, -128)
    struct.pack_into("<I", header, 4, y.size)
    struct.pack_into("<dd", header, 8, float(x[0]), float(x[-1]))
    struct.pack_into("<I", header, 24, 1)
    header[28], header[29] = 1, 2
    header[36:40] = b"4.0\x00"
    header[88:100] = b"spc sample\x00\x00"
    sub = bytearray(32)
    struct.pack_into("b", sub, 1, -128)
    path.write_bytes(bytes(header) + bytes(sub) + np.asarray(y, dtype="<f4").tobytes())
    return path
