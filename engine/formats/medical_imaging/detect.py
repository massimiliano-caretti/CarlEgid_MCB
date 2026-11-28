"""
Which files are medical images. inspect_file asks for every file, so the checks read at most a few hundred bytes:

  DICOM        .dcm / .dicom, a file named DICOMDIR, or any file with the 128-byte preamble + "DICM"
  NIfTI        .nii, .nii.gz (NIfTI-1 and NIfTI-2)
  NRRD         .nrrd, .nhdr (detached header), magic "NRRD000"
  MetaImage    .mha, .mhd (text header "Key = Value")
  Analyze 7.5  .hdr with a 348-byte binary header (sizeof_hdr), or its .img; a Radiance .hdr ("#?RADIANCE") and a
               disk image .img without a header next to it are not medical images
"""

from __future__ import annotations

import struct
from pathlib import Path

DICOM_SUFFIXES = (".dcm", ".dicom")           # .dic is also a spelling dictionary: by its magic only
VOLUME_SUFFIXES = (".nii", ".nii.gz", ".nrrd", ".nhdr", ".mha", ".mhd", ".hdr", ".img")


def _head(path: Path, size: int) -> bytes:
    try:
        with open(path, "rb") as handle:
            return handle.read(size)
    except OSError:
        return b""


def is_dicomdir(path: Path | str) -> bool:
    return Path(path).name.upper() == "DICOMDIR"


def has_dicom_magic(path: Path | str) -> bool:
    return _head(Path(path), 132)[128:132] == b"DICM"


def is_dicom_file(path: Path | str) -> bool:
    path = Path(path)
    if not path.is_file():
        return False
    if path.suffix.lower() in DICOM_SUFFIXES or is_dicomdir(path):
        return True
    return has_dicom_magic(path)


def compound_suffix(path: Path | str) -> str:
    name = Path(path).name.lower()
    return ".nii.gz" if name.endswith(".nii.gz") else Path(name).suffix


def analyze_header(path: Path) -> bool:
    """A 348-byte Analyze 7.5 / NIfTI-pair header (sizeof_hdr 348 in either byte order)."""
    head = _head(path, 4)
    return len(head) == 4 and 348 in (struct.unpack("<i", head)[0], struct.unpack(">i", head)[0])


def is_volume_file(path: Path | str) -> bool:
    path = Path(path)
    if not path.is_file():
        return False
    suffix = compound_suffix(path)
    if suffix not in VOLUME_SUFFIXES:
        return False
    if suffix == ".hdr":
        return analyze_header(path)
    if suffix == ".img":
        header = path.with_suffix(".hdr")
        return header.is_file() and analyze_header(header)
    if suffix in (".nrrd", ".nhdr"):
        return _head(path, 7) == b"NRRD000"
    if suffix in (".mha", ".mhd"):
        head = _head(path, 2048).decode("latin-1")
        return any(key in head for key in ("NDims", "DimSize", "ObjectType", "ElementType"))
    return True


def is_medical_file(path: Path | str) -> bool:
    return is_volume_file(path) or is_dicom_file(path)
