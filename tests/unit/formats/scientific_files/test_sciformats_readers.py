"""
Scientific file readers (engine/formats/scientific_files): detection (and what is NOT claimed), sequences, alignments, variants,
features, single-cell matrices, structures, FITS and infrared spectra, on small synthetic files.
"""

from __future__ import annotations

import gzip
import struct
from pathlib import Path

import numpy as np
import pytest

from engine.core.settings import ScienceSettings
from engine.formats.scientific_files import ScienceError
from engine.formats.scientific_files.describe import describe, short_description
from engine.formats.scientific_files.detect import science_family
from tests.integration import test_sciformats_samples as samples


def _describe(path: Path, outputs: Path | None = None, **settings) -> tuple[str, list[Path]]:
    return describe(path, ScienceSettings(**settings), outputs)


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

def test_families_by_content(tmp_path):
    x, y = samples.synthetic_ir()
    expected = {
        samples.write_fasta(tmp_path / "a.fasta"): "sequence",
        samples.write_fastq(tmp_path / "r.fastq.gz", 20): "sequence",
        samples.write_sam(tmp_path / "a.sam"): "alignment",
        samples.write_bam(tmp_path / "a.bam"): "alignment",
        samples.write_cram(tmp_path / "a.cram"): "alignment",
        samples.write_vcf(tmp_path / "v.vcf"): "variants",
        samples.write_vcf(tmp_path / "v2.vcf.gz"): "variants",
        samples.write_bcf(tmp_path / "v.bcf"): "variants",
        samples.write_bed(tmp_path / "f.bed"): "features",
        samples.write_gtf(tmp_path / "f.gtf"): "features",
        samples.write_mtx(tmp_path / "mtx"): "singlecell",
        samples.write_pdb(tmp_path / "p.pdb"): "structure",
        samples.write_cif(tmp_path / "p.cif"): "structure",
        samples.write_fits(tmp_path / "i.fits"): "fits",
        samples.jcamp_affn(tmp_path / "s.jdx", x, y): "spectrum",
        samples.write_spa(tmp_path / "s.spa", x, y): "spectrum",
        samples.write_spc(tmp_path / "s.spc", x, y): "spectrum",
    }
    for path, family in expected.items():
        assert science_family(path) == family, path.name


def test_files_of_other_readers_are_not_claimed(tmp_path):
    """vCard .vcf, Garmin .fit, Palm .pdb, ordinary CSV / text / TIFF: left to the readers that owned them."""
    cases = {
        "contacts.vcf": b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Mario Rossi\r\nEND:VCARD\r\n",
        "ride.fit": b"\x0e\x10\x00\x00\x00\x00\x00\x00.FIT" + b"\x00" * 20,
        "book.pdb": b"MyBook".ljust(60, b"\x00") + b"TEXtREAd" + b"\x00" * 40,
        "sales.csv": b"month,amount\n" + b"".join(b"%d,%d\n" % (i, i * 3 % 17) for i in range(300)),
        "notes.txt": b"hello world\nthis is text\n",
        "reads.fasta": b"not a fasta at all\n",
        "regions.bed": b"some words here\n",
        "data.cif": b"plain text that is no CIF\n",
        "weird.spc": b"\x00\x00",
        "measure.1": b"not an opus file",
    }
    for name, data in cases.items():
        path = tmp_path / name
        path.write_bytes(data)
        assert science_family(path) is None, name
    spectrum_like = tmp_path / "ir.csv"
    x, y = samples.synthetic_ir(1200)
    spectrum_like.write_text("wavenumber,absorbance\n" + "".join(f"{a:.3f},{b:.5f}\n" for a, b in zip(x, y)))
    assert science_family(spectrum_like) == "spectrum"
    uv = tmp_path / "uv.csv"                         # a UV-Vis spectrum in nm (200-800): not infrared
    uv.write_text("".join(f"{200 + i * 0.5:.1f},{0.1:.3f}\n" for i in range(1200)))
    assert science_family(uv) is None


# --------------------------------------------------------------------------- #
# Sequences
# --------------------------------------------------------------------------- #

def test_fasta_statistics(tmp_path):
    text, files = _describe(samples.write_fasta(tmp_path / "a.fasta"))
    assert files == []
    assert "Sequences: 3 sequences" in text and "total length 28 bp" in text
    assert "min 4, mean 9.3, max 14, N50 14" in text
    assert "GC content 46.15% (of non-N bases); N 7.143%" in text and "First names: s1, s2, s3" in text


def test_protein_fasta_has_no_gc(tmp_path):
    path = tmp_path / "p.faa"
    path.write_text(">sp|P1|TEST\nMKWVTFISLLFLFSSAYSRGVFRRDTHKSEIAHRFKDLGEEHFKGLVLIAFSQYLQQCPF\n")
    text, _ = _describe(path)
    assert "Alphabet: protein" in text and "GC content" not in text


def test_fastq_quality_and_bounded_estimate(tmp_path):
    path = samples.write_fastq(tmp_path / "r.fastq.gz", 2000)
    text, _ = _describe(path)
    assert "Reads: 2,000 sequences" in text and "N50 100" in text
    assert "Base quality (Phred+33): mean " in text and "range 20-40" in text and ">=Q20 100.0%" in text
    big = samples.write_fastq(tmp_path / "big.fastq.gz", 30000, seed=2)
    bounded, _ = _describe(big, max_records=3000)
    assert "Reads: 3,000 sequences read (first 3,000 records read; whole file estimated ~" in bounded
    estimate = int(bounded.split("estimated ~")[1].split(")")[0].replace(",", ""))
    assert 3000 < estimate <= 60000                     # an estimate from the compressed share, not a count
    assert short_description(path, ScienceSettings()).startswith("FASTQ: 2,000 reads, N50 100, GC ")


# --------------------------------------------------------------------------- #
# Alignments, variants, features
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("name", ["a.sam", "a.bam"])
def test_sam_and_bam(tmp_path, name):
    path = samples.write_sam(tmp_path / name) if name.endswith(".sam") else samples.write_bam(tmp_path / name)
    text, _ = _describe(path)
    assert "References: 2, total 1,500 bp: chr1 (1,000), chr2 (500)" in text
    assert "Read groups (1): rg1 SM=sampleA PL=ILLUMINA" in text and "Programs (1): bwa 0.7.17" in text
    assert "Reads: 4; mapped 75.0%, unmapped 25.0%" in text and "duplicates 25.0%" in text
    assert "mean mapping quality 43.3" in text
    assert "r4\t1025\tchr2\t5\t30\t2M1I1M" in text


def test_cram_header_and_truncated_bam(tmp_path):
    text, _ = _describe(samples.write_cram(tmp_path / "a.cram"))
    assert text.startswith("CRAM 3.0 alignment file") and "References: 2, total 1,500 bp" in text
    assert "Reads: not decoded" in text or "Reads: " in text
    broken = tmp_path / "broken.bam"
    broken.write_bytes(gzip.compress(b"BAM\x01" + struct.pack("<i", 10 ** 9)))
    with pytest.raises(ScienceError, match="refused"):
        _describe(broken)


@pytest.mark.parametrize("name", ["v.vcf", "v.vcf.gz"])
def test_vcf(tmp_path, name):
    text, _ = _describe(samples.write_vcf(tmp_path / name))
    assert "format VCFv4.2" in text and "Reference: GRCh38" in text and "Samples: 2: S1, S2" in text
    assert "INFO fields (1): DP (1, Integer)" in text and "FORMAT fields (1): GT (1, String)" in text
    assert "Records: 5" in text
    assert "SNV 3" in text and "deletion 1" in text and "insertion 1" in text and "structural / symbolic 1" in text
    assert "Multi-allelic sites 1; FILTER PASS 80.0%" in text and "(Ti/Tv): 0.50" in text


def test_bcf(tmp_path):
    text, _ = _describe(samples.write_bcf(tmp_path / "v.bcf"))
    assert text.startswith("BCF file") and "Samples: 2: S1, S2" in text and "Records: 3" in text
    assert "Records per chromosome (top): chr1 2, chr2 1" in text and "FILTER PASS 66.7%" in text


def test_bed_and_gtf(tmp_path):
    bed, _ = _describe(samples.write_bed(tmp_path / "f.bed"))
    assert "Features: 3; total span 245 bp" in bed and "BED6" in bed and "Strands: + 2, - 1" in bed
    gtf, _ = _describe(samples.write_gtf(tmp_path / "f.gtf"))
    assert "By type: gene 2, transcript 1, exon 1" in gtf and "Distinct genes 2, transcripts 1" in gtf


# --------------------------------------------------------------------------- #
# Single-cell, structures
# --------------------------------------------------------------------------- #

def test_h5ad_and_loom(tmp_path):
    pytest.importorskip("h5py")
    text, _ = _describe(samples.write_h5ad(tmp_path / "x.h5ad"))
    assert "4 observations (cells) x 3 variables (genes)" in text and "X: 4 x 3 dense" in text
    assert "cell_type (categorical, 2 categories: T cell, B cell)" in text and "n_genes (numeric)" in text
    assert "layers: counts 4 x 3" in text and "obsm: X_umap 4 x 2" in text and "uns: neighbors" in text
    loom, _ = _describe(samples.write_loom(tmp_path / "x.loom"))
    assert "5 genes (rows) x 7 cells (columns)" in loom and "Column (cell) attributes: CellID" in loom


def test_h5ad_without_h5py_says_what_to_install(tmp_path, monkeypatch):
    pytest.importorskip("h5py")
    import builtins

    path = samples.write_h5ad(tmp_path / "x.h5ad")
    real_import = builtins.__import__

    def no_h5py(name, *args, **kwargs):
        if name == "h5py":
            raise ImportError("no h5py")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_h5py)
    with pytest.raises(ScienceError, match="pip install h5py"):
        _describe(path)


def test_10x_mtx_with_companions(tmp_path):
    text, _ = _describe(samples.write_mtx(tmp_path / "mtx"))
    assert "3 x 4, 2 stored values" in text
    assert "features.tsv.gz: 3 features (rows match the matrix)" in text and "Antibody Capture 1" in text
    assert "barcodes.tsv: 4 barcodes (columns match the matrix)" in text and "10x Genomics" in text


def test_pdb_and_mmcif(tmp_path):
    pdb, _ = _describe(samples.write_pdb(tmp_path / "p.pdb"))
    assert "entry 1ABC" in pdb and "Method: X-RAY DIFFRACTION; resolution: 1.80 Å" in pdb
    assert "chain A: 2 residues (protein) MG" in pdb and "chain B: 1 residues (protein) K" in pdb
    assert "Ligands: ATP (ADENOSINE-5'-TRIPHOSPHATE)" in pdb and "Ions / additives: MG" in pdb and "Waters: 2" in pdb
    cif, _ = _describe(samples.write_cif(tmp_path / "p.cif"))
    assert "entry 9XYZ" in cif and "Title: Cryo-EM structure of a test complex" in cif
    assert "Method: ELECTRON MICROSCOPY; resolution: 3.2 Å" in cif
    assert "chain A: 2 residues (protein) AW" in cif and "chain C: 1 residues (nucleic acid)" in cif
    assert "Ligands: NAG" in cif and "Waters: 1" in cif


# --------------------------------------------------------------------------- #
# FITS
# --------------------------------------------------------------------------- #

def test_fits_hdus_preview_and_table_spectrum(tmp_path):
    from PIL import Image

    path = samples.write_fits(tmp_path / "i.fits")
    outputs = tmp_path / "outputs"
    text, files = _describe(path, outputs)
    assert "2 HDUs" in text and "HDU 0 PRIMARY: image 80 x 64, BITPIX 16, WCS celestial (RA---TAN, DEC--TAN)" in text
    assert "OBJECT=M42; TELESCOP=TESTSCOPE; INSTRUME=CAM1; DATE-OBS=2026-01-02; EXPTIME=30.0; FILTER=R" in text
    assert "HDU 1 BINTABLE 'SPECTRUM': table 50 rows x 2 columns: WAVELENGTH [E, Angstrom], FLUX [E, erg/s/cm2/A]" in text
    assert [f.name for f in files] == ["i_hdu0.png", "i_spectrum.png"]
    assert "zscale 100 .. 150" in text
    preview = np.asarray(Image.open(files[0]).convert("L"))
    assert preview.shape == (64, 80) and preview[64 - 1 - 30, 40] > 200 and preview[2, 2] < 30    # origin bottom left
    again, more = _describe(path, outputs)                 # never overwriting
    assert [f.name for f in more] == ["i_hdu0_2.png", "i_spectrum_2.png"] and files[0].exists()
    assert short_description(path, ScienceSettings()) == "FITS: 2 HDUs (image 80x64; table 50 rows), M42, TESTSCOPE, CAM1"


def test_fits_1d_spectrum_gzip_and_truncation(tmp_path):
    path = samples.write_fits_1d(tmp_path / "s.fits")
    text, files = _describe(path, tmp_path / "out")
    assert "Spectrum in HDU 0: 200 points, WAVE Angstrom 5000 .. 5398" in text and len(files) == 1
    packed = tmp_path / "s.fits.gz"
    packed.write_bytes(gzip.compress(path.read_bytes()))
    assert science_family(packed) == "fits"
    assert "Spectrum in HDU 0: 200 points" in _describe(packed, tmp_path / "out")[0]
    cut = tmp_path / "cut.fits"
    cut.write_bytes(path.read_bytes()[:1000])
    with pytest.raises(ScienceError, match="truncated"):
        _describe(cut)


def test_zscale_matches_astropy_when_installed():
    astropy = pytest.importorskip("astropy.visualization")
    from engine.formats.scientific_files.fits import zscale

    rng = np.random.default_rng(3)
    image = rng.normal(100, 5, (200, 200))
    image[90:110, 90:110] += 500
    ours = zscale(image)
    theirs = astropy.ZScaleInterval().get_limits(image)
    assert abs(ours[0] - theirs[0]) < 3 and abs(ours[1] - theirs[1]) < 3


# --------------------------------------------------------------------------- #
# Infrared spectra
# --------------------------------------------------------------------------- #

def _peaks(text: str) -> list[float]:
    rows = [line.split() for line in text.splitlines() if line.startswith("  ") and line.strip()[:1].isdigit()]
    return [float(r[1]) for r in rows]


@pytest.mark.parametrize("kind", ["jdx", "spa", "spc", "csv"])
def test_ir_formats_give_the_same_peaks(tmp_path, kind):
    x, y = samples.synthetic_ir()
    if kind == "jdx":
        path = samples.jcamp_affn(tmp_path / "s.jdx", x, y)
    elif kind == "spa":
        path = samples.write_spa(tmp_path / "s.spa", x, y)
    elif kind == "spc":
        path = samples.write_spc(tmp_path / "s.spc", x, y)
    else:
        path = tmp_path / "s.csv"
        path.write_text("Wavenumber (cm-1),Absorbance\n" + "".join(f"{a:.4f},{b:.6f}\n" for a, b in zip(x, y)))
    text, files = _describe(path, tmp_path / "outputs")
    assert "x: cm-1" in text and "range 400.0 - 4000.0; 1,800 points" in text and "read as absorbance" in text
    peaks = _peaks(text)
    assert len(peaks) == 3 and abs(peaks[0] - 2920) < 4 and abs(peaks[1] - 1715) < 4 and abs(peaks[2] - 1050) < 4
    assert "C=O stretch (ketones, carboxylic acids)" in text and "C-H stretch (alkyl CH2 / CH3)" in text
    assert "TENTATIVE" in text and "wavenumbers decreasing left to right" in text
    assert len(files) == 1 and files[0].suffix == ".png"


def test_transmittance_detected_and_dips_found(tmp_path):
    x, y = samples.synthetic_ir()
    path = tmp_path / "t.csv"
    path.write_text("".join(f"{a:.4f}\t{100 * 10 ** -b:.4f}\n" for a, b in zip(x, y)))
    text, _ = _describe(path)
    assert "read as transmittance (detected from the values (baseline near 100 with dips))" in text
    assert len(_peaks(text)) == 3 and "dips of the transmittance" in text


def test_jcamp_compressed_dif_dup_and_check_value(tmp_path):
    from engine.formats.scientific_files.spectra import asdf_values, read_jcamp

    assert asdf_values("1 2 3 3 2 1 0 -1 -2 -3") == [1, 2, 3, 3, 2, 1, 0, -1, -2, -3]
    assert asdf_values("1BCCBA@abc") == [1, 2, 3, 3, 2, 1, 0, -1, -2, -3]
    assert asdf_values("1JJ%jjjjjj") == [1, 2, 3, 3, 2, 1, 0, -1, -2, -3]
    assert asdf_values("1JT%jX") == [1, 2, 3, 3, 2, 1, 0, -1, -2, -3]
    path = tmp_path / "c.dx"
    path.write_text("##TITLE=compressed\n##JCAMP-DX=5.01\n##XUNITS=1/CM\n##YUNITS=ABSORBANCE\n##FIRSTX=1000\n"
                    "##LASTX=1010\n##NPOINTS=11\n##XFACTOR=1\n##YFACTOR=1\n##XYDATA=(X++(Y..Y))\n"
                    "1000A0JT%jX\n1010FJ\n##END=\n")
    spectrum = read_jcamp(path)
    # the second line starts with the check value 6 (the last Y of the first line), then +1
    assert spectrum.y.tolist() == [10, 11, 12, 12, 11, 10, 9, 8, 7, 6, 7]
    assert spectrum.x.tolist() == [float(v) for v in range(1000, 1011)]


def test_opus_without_brukeropus_says_what_to_install(tmp_path, monkeypatch):
    import builtins

    from engine.formats.scientific_files.spectra import read_opus

    path = tmp_path / "sample.0"
    path.write_bytes(b"\x0a\x0a\xfe\xfe" + b"\x00" * 100)
    assert science_family(path) == "spectrum"
    real_import = builtins.__import__

    def no_brukeropus(name, *args, **kwargs):
        if name == "brukeropus":
            raise ImportError("missing")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_brukeropus)
    with pytest.raises(ScienceError, match="pip install brukeropus"):
        read_opus(path)


def test_opus_damaged_file_is_a_clean_error(tmp_path):
    pytest.importorskip("brukeropus")
    path = tmp_path / "sample.0"
    path.write_bytes(b"\x0a\x0a\xfe\xfe" + b"\x00" * 100)
    with pytest.raises(ScienceError):
        _describe(path)
