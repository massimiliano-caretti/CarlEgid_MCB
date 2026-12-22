"""
Scientific file formats, read locally and bounded: what inspect_file, summarize_document and the uploads' one-line
description say about them (the tool layer is engine/tools/formats/scientific_files.py).

  detect.py       which family a file belongs to (extension + magic bytes, a few KB at most: asked for every file)
  textio.py       bounded line readers over plain / gzip / BGZF / bz2 / xz files (byte, record and time budgets),
                  with the compressed position so the size of a huge file can be estimated from a sample
  sequences, alignments, variants, features, singlecell, structures: the bioinformatics readers (FASTA / FASTQ,
                  SAM / BAM / CRAM, VCF / BCF, BED / GFF / GTF, AnnData / loom / 10x, PDB / mmCIF) moved to
                  engine/domains/science/bioinformatics/formats (the Bioinformatics agent's package); these names stay aliases
  fits.py         FITS: every HDU (pure-Python 2880-byte header blocks), image preview with the zscale stretch, binary
                  / ASCII table columns with units, 1-D spectra drawn with their wavelength axis
  spectra.py      FTIR readers: JCAMP-DX (AFFN / ASDF: SQZ, DIF, DUP), Thermo OMNIC .spa, Galactic .spc, Bruker
                  OPUS (brukeropus when installed), two-column CSV / TXT recognised by content
  ftir.py         a spectrum's units, range, resolution, prominence-based peaks and TENTATIVE band assignments
  slides.py       whole-slide images (.svs, .ndpi, .mrxs, .scn, .vms, pyramidal TIFF / OME-TIFF): levels, microns
                  per pixel, objective, thumbnail, tissue fraction, H&E stain check. Health data: label / macro
                  images never read unless asked; identifiers in the slide properties masked
  instruments.py  ANDI chromatography / MS (.cdf, its own netCDF 3 reader), mzML, XRDML and a Bruker TopSpin
                  processed 1D NMR spectrum (1r + procs) or raw FID (fid + acqus, processed by bruker_fid.py): the
                  trace (TIC, detector signal, diffractogram, spectrum in ppm), its metadata and a plot; chem_analyze
                  reads them as x-y data
  plot.py         Pillow line plots (spectra) and image saving for the previews
  describe.py     one entry point per use: describe(path) for inspect_file, short_description(path) for uploads

Every reader treats the file as untrusted: sizes, counts and times are bounded, nothing in the file is executed, and
optional libraries (h5py, tifffile, openslide, astropy, brukeropus, pysam) are imported only when present: without
them the reader says what to install instead of failing.
"""

from __future__ import annotations

from engine.formats.scientific_files.detect import is_science_file, science_family


class ScienceError(ValueError):
    """A scientific file that cannot be read (the text says why)."""


def science_settings(settings):
    from engine.core.settings import ScienceSettings

    return getattr(settings, "science", None) or ScienceSettings()


__all__ = ["ScienceError", "is_science_file", "science_family", "science_settings"]
