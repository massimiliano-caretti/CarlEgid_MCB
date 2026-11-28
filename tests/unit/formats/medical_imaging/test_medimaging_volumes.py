"""
I56 research volumes (engine/formats/medical_imaging/volumes.py), with files made in the tests (nibabel; NRRD and MetaImage
written by hand):

  - NIfTI-1 (.nii, .nii.gz), NIfTI-2, a NIfTI pair and Analyze 7.5 (.hdr/.img): format, voxel size, orientation from
    the affine, the data in (i, j, k) order, intensity statistics, 4-D (time) volumes;
  - NRRD: attached raw / gzip / bzip2 data, a detached .nhdr (a data file outside the folder refused), space LPS
    converted to RAS; MetaImage .mha (LOCAL) and .mhd + .raw / zlib, ITK LPS converted to RAS;
  - a volume above the memory budget is read with a stride; a truncated file is a readable error;
  - detection: a Radiance .hdr and a disk image .img are not medical images;
  - inspect_file / medical_image: the notice, the planes preview, the slice viewer; an uploaded volume is described.
"""

from __future__ import annotations

import asyncio
import bz2
import gzip
import zlib
from pathlib import Path

import nibabel
import numpy as np
import pytest

from tests.unit.formats.medical_imaging.test_medimaging_dicom import make_context, run


def grid(shape=(5, 6, 7)) -> np.ndarray:
    i, j, k = np.indices(shape)
    return (i + 10 * j + 100 * k).astype(np.int16)


def affine_ras(spacing=(1.5, 2.0, 3.0), origin=(-10.0, 5.0, 20.0)) -> np.ndarray:
    affine = np.diag([*spacing, 1.0])
    affine[:3, 3] = origin
    return affine


def write_nrrd(path: Path, data: np.ndarray, encoding: str = "raw", space: str = "left-posterior-superior",
               detached: str | None = None) -> Path:
    raw = np.asfortranarray(data).tobytes(order="F")
    payload = {"raw": raw, "gzip": gzip.compress(raw), "bzip2": bz2.compress(raw)}[encoding]
    header = ["NRRD0004", "type: short", "dimension: 3", f"sizes: {' '.join(map(str, data.shape))}",
              "endian: little", f"encoding: {encoding}", f"space: {space}",
              "space directions: (1.5,0,0) (0,2,0) (0,0,3)", "space origin: (10,-5,20)", "description:=phantom"]
    if detached:
        header.append(f"data file: {detached}")
        path.write_bytes(("\n".join(header) + "\n").encode())
        (path.parent / detached).write_bytes(payload) if not detached.startswith("..") else None
    else:
        path.write_bytes(("\n".join(header) + "\n\n").encode() + payload)
    return path


def write_mha(path: Path, data: np.ndarray, compressed: bool = False, detached: bool = False) -> Path:
    raw = np.asfortranarray(data).tobytes(order="F")
    payload = zlib.compress(raw) if compressed else raw
    header = ["ObjectType = Image", "NDims = 3", "BinaryData = True", "BinaryDataByteOrderMSB = False",
              f"CompressedData = {'True' if compressed else 'False'}", "TransformMatrix = 1 0 0 0 1 0 0 0 1",
              "Offset = 10 -5 20", "ElementSpacing = 1.5 2 3", f"DimSize = {' '.join(map(str, data.shape))}",
              "AnatomicalOrientation = RAI", "ElementType = MET_SHORT"]
    if detached:
        (path.with_suffix(".raw")).write_bytes(payload)
        header.append(f"ElementDataFile = {path.with_suffix('.raw').name}")
        path.write_text("\n".join(header) + "\n")
    else:
        header.append("ElementDataFile = LOCAL")
        path.write_bytes(("\n".join(header) + "\n").encode() + payload)
    return path


def read(path: Path, budget: int = 10 ** 8):
    from engine.formats.medical_imaging.volumes import read_volume

    return read_volume(path, budget, 10 ** 9)


# --------------------------------------------------------------------------- #
# NIfTI / Analyze
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("name, kind, expected", [
    ("a.nii", nibabel.Nifti1Image, "NIfTI-1"), ("a.nii.gz", nibabel.Nifti1Image, "NIfTI-1"),
    ("b.nii", nibabel.Nifti2Image, "NIfTI-2"), ("pair.hdr", nibabel.Nifti1Pair, "NIfTI-1 pair"),
])
def test_nifti_versions(tmp_path, name, kind, expected):
    from engine.formats.medical_imaging import is_medical_file

    data = grid()
    path = tmp_path / name
    kind(data, affine_ras()).to_filename(str(path))
    assert is_medical_file(path)
    volume, lines = read(path)
    assert expected in lines[0] and "dimensions 5 x 6 x 7" in lines[0]
    assert any("Voxel size 1.5 x 2 x 3" in line for line in lines)
    assert volume.orientation() == "RAS" and volume.spacing == pytest.approx((1.5, 2.0, 3.0))
    assert np.array_equal(np.asarray(volume.data), data)
    if name == "pair.hdr":
        assert is_medical_file(tmp_path / "pair.img")
        same, _ = read(tmp_path / "pair.img")
        assert np.array_equal(np.asarray(same.data), data)


def test_analyze_and_orientation_flip(tmp_path):
    data = grid()
    path = tmp_path / "old.hdr"
    nibabel.AnalyzeImage(data, np.diag([2.0, 2.0, 2.0, 1.0])).to_filename(str(path))
    volume, lines = read(path)
    assert "Analyze 7.5" in lines[0] and volume.data.shape == (5, 6, 7)
    flipped = affine_ras()
    flipped[0, 0] = -1.5                       # LAS: x runs towards the left
    nibabel.Nifti1Image(data, flipped).to_filename(str(tmp_path / "las.nii"))
    las, _ = read(tmp_path / "las.nii")
    assert las.orientation() == "LAS"
    canonical = las.canonical()
    assert canonical.orientation() == "RAS" and float(canonical.data[0, 0, 0]) == float(data[4, 0, 0])


def test_four_d_and_statistics(tmp_path):
    from engine.formats.medical_imaging.reading import open_target

    data = np.stack([grid(), grid() + 1000], axis=-1)
    image = nibabel.Nifti1Image(data, affine_ras())
    image.header.set_xyzt_units("mm", "sec")
    image.header["pixdim"][4] = 2.0
    path = tmp_path / "bold.nii.gz"
    image.to_filename(str(path))

    from engine.core.settings import get_settings

    opened = open_target(path, get_settings())
    text = "\n".join(opened.lines)
    assert "time step 2 sec" in text and "4-D: 2 volumes" in text
    assert "Intensities: min 0, max 1654" in text


def test_budget_reads_with_a_stride(tmp_path):
    data = np.zeros((40, 40, 40), dtype=np.int16)
    nibabel.Nifti1Image(data, np.eye(4)).to_filename(str(tmp_path / "big.nii"))
    volume, _ = read(tmp_path / "big.nii", budget=10_000)
    assert volume.stride > 1 and volume.data.size <= 10_000
    assert volume.spacing[0] == pytest.approx(float(volume.stride))


# --------------------------------------------------------------------------- #
# NRRD / MetaImage
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("encoding", ["raw", "gzip", "bzip2"])
def test_nrrd_attached(tmp_path, encoding):
    data = grid()
    volume, lines = read(write_nrrd(tmp_path / f"v_{encoding}.nrrd", data, encoding))
    assert np.array_equal(volume.data, data)
    assert f"encoding {encoding}" in lines[0] and any("description: phantom" in line for line in lines)
    assert volume.orientation() == "LPS"                      # LPS space, positive directions
    assert volume.affine[:3, 3] == pytest.approx([-10, 5, 20])
    assert volume.spacing == pytest.approx((1.5, 2.0, 3.0))


def test_nrrd_detached_and_refused_outside(tmp_path):
    from engine.formats.medical_imaging import MedImagingError

    data = grid()
    volume, _ = read(write_nrrd(tmp_path / "v.nhdr", data, detached="v.raw"))
    assert np.array_equal(volume.data, data)
    (tmp_path / "secret.raw").write_bytes(np.asfortranarray(data).tobytes(order="F"))
    inner = tmp_path / "inner"
    inner.mkdir()
    with pytest.raises(MedImagingError, match="outside the header's folder"):
        read(write_nrrd(inner / "evil.nhdr", data, detached="../secret.raw"))
    truncated = tmp_path / "short.nrrd"
    truncated.write_bytes(write_nrrd(tmp_path / "full.nrrd", data).read_bytes()[:-50])
    with pytest.raises(MedImagingError, match="shorter than the header"):
        read(truncated)


@pytest.mark.parametrize("compressed, detached", [(False, False), (True, False), (False, True), (True, True)])
def test_metaimage(tmp_path, compressed, detached):
    data = grid()
    path = write_mha(tmp_path / ("v.mhd" if detached else "v.mha"), data, compressed, detached)
    volume, lines = read(path)
    assert np.array_equal(volume.data, data)
    assert "Format MetaImage, MET_SHORT, dimensions 5 x 6 x 7" in lines[0]
    assert volume.orientation() == "LPS"                      # ITK identity matrix = LPS
    assert volume.affine[:3, 3] == pytest.approx([-10, 5, 20])


def test_detection_of_look_alikes(tmp_path):
    from engine.formats.medical_imaging import is_medical_file

    radiance = tmp_path / "sky.hdr"
    radiance.write_bytes(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 2 +X 2\n" + b"\0" * 16)
    disk = tmp_path / "disk.img"
    disk.write_bytes(b"\0" * 4096)
    fake_mha = tmp_path / "notes.mha"
    fake_mha.write_text("just text")
    assert not any(is_medical_file(p) for p in (radiance, disk, fake_mha))


# --------------------------------------------------------------------------- #
# Tools and uploads
# --------------------------------------------------------------------------- #

def test_inspect_and_slices_of_a_nifti(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.formats.medical_imaging import MedicalImageTool

    path = tmp_path / "brain.nii.gz"
    nibabel.Nifti1Image(grid((20, 24, 16)), affine_ras()).to_filename(str(path))
    context = make_context(services)
    result = run(InspectFileTool(), {"path": str(path)}, context)
    assert result.ok, result.output
    assert result.output.startswith("CarlEgid is not a medical device")
    assert "Format NIfTI-1" in result.output and "orientation RAS" in result.output
    assert result.preview["preview_kind"] == "medimage"
    assert result.preview["counts"] == {"axial": 16, "coronal": 24, "sagittal": 20}
    sliced = run(MedicalImageTool(), {"path": str(path), "action": "slices", "plane": "sagittal", "slices": [1, 10]},
                 context)
    assert sliced.ok and "sagittal: slices 1, 10 of 20" in sliced.output
    cine = run(MedicalImageTool(), {"path": str(path), "action": "cine"}, context)
    assert not cine.ok and "not a cine" in cine.output


def test_uploaded_volume_is_described(services, tmp_path):
    from engine.api.routes.files.files import describe_medical_upload

    path = write_nrrd(tmp_path / "v.nrrd", grid())
    info = services.files.save_bytes("upload-vol", "v.nrrd", path.read_bytes())
    described = asyncio.run(describe_medical_upload(services, info))
    assert described["description"].startswith("NRRD volume 5 x 6 x 7, voxel 1.5 x 2 x 3 mm, orientation LPS")
