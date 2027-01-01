"""
I55 DICOM (engine/formats/medical_imaging, engine/tools/formats/medical_imaging.py), with files made in the tests by pydicom:

  - detection (.dcm, DICOMDIR, magic bytes; a hunspell .dic is not DICOM), metadata with the identifiers hidden
    ("PatientName: present") unless asked, the transfer syntaxes that decode here (JPEG 2000 through Pillow) and a
    clear message for one that does not (JPEG-LS: pylibjpeg / GDCM missing);
  - a CT series given out of order assembled by ImagePositionPatient (Hounsfield units, spacing, RAS orientation),
    axial / coronal / sagittal planes with their true proportions, the window from the file / presets / center-width,
    MONOCHROME1 inverted;
  - an ultrasound cine: GIF (and MP4 when ffmpeg exists), burned-in text warning;
  - a DICOMDIR "CD": studies and series, a record pointing outside the CD ignored;
  - anonymization verified tag by tag (PS3.15 basic profile, UIDs remapped consistently across files and references,
    private tags / overlays / free text removed, patient numbering, options, mask_regions, DICOMDIR written);
  - the tools: inspect_file / summarize_document / medical_image / anonymize_dicom results start with the notice,
    never show the identifiers by default, open the slice viewer; a remote chat model is refused;
  - health data: the chat is marked; an expert call of a marked chat ALWAYS asks with the health warning (even with
    approval auto) or is refused (remote_calls: refuse); an unmarked chat is unchanged;
  - the slice viewer route: owner 200, another user / guest 404; upload description without identifiers;
  - tool selection by keyword only, unrelated prompts byte-identical; a multi-turn ChatRunner turn.
"""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pydicom
import pytest
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.sequence import Sequence
from pydicom.uid import (CTImageStorage, ExplicitVRLittleEndian, JPEG2000Lossless, JPEGLSLossless, MRImageStorage,
                         UltrasoundMultiFrameImageStorage, generate_uid)

PATIENT = {"PatientName": "Rossi^Mario", "PatientID": "PID-778899", "PatientBirthDate": "19600214"}


def base_dataset(sop_class, modality: str, study: str, series: str, **extra) -> Dataset:
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = sop_class
    sop = generate_uid()
    meta.MediaStorageSOPInstanceUID = sop
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = Dataset()
    ds.file_meta = meta
    ds.SOPClassUID, ds.SOPInstanceUID = sop_class, sop
    ds.StudyInstanceUID, ds.SeriesInstanceUID = study, series
    ds.FrameOfReferenceUID = extra.pop("frame_of_reference", generate_uid())
    for key, value in PATIENT.items():
        setattr(ds, key, value)
    ds.PatientSex, ds.PatientAge = "M", "064Y"
    ds.Modality = modality
    ds.StudyDate, ds.StudyTime, ds.StudyID = "20240305", "101500", "S77"
    ds.AccessionNumber = "ACC-55501"
    ds.InstitutionName = "Ospedale San Gerardo"
    ds.ReferringPhysicianName = "Bianchi^Luca"
    ds.StudyDescription = "TORACE MDC Rossi"
    ds.SeriesNumber = 3
    ds.SeriesDescription = "Assiale 2.5"
    ds.Manufacturer = "ACME"
    ds.InstanceNumber = 1
    for key, value in extra.items():
        setattr(ds, key, value)
    return ds


def set_pixels(ds: Dataset, array: np.ndarray, signed: bool, bits: int = 16) -> None:
    ds.Rows, ds.Columns = array.shape[-2], array.shape[-1]
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = getattr(ds, "PhotometricInterpretation", "MONOCHROME2")
    ds.BitsAllocated, ds.BitsStored, ds.HighBit = bits, bits, bits - 1
    ds.PixelRepresentation = 1 if signed else 0
    ds.PixelData = array.astype({(16, True): np.int16, (16, False): np.uint16, (8, False): np.uint8}[(bits, signed)]).tobytes()


def ct_series(folder: Path, count: int = 6, rows: int = 32, columns: int = 24, private: bool = True) -> list[Path]:
    """An axial CT series; files named out of order and InstanceNumber reversed (the position must win)."""
    folder.mkdir(parents=True, exist_ok=True)
    study, series, frame = generate_uid(), generate_uid(), generate_uid()
    paths, sops = [], []
    for k in range(count):
        ds = base_dataset(CTImageStorage, "CT", study, series, frame_of_reference=frame)
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.ImagePositionPatient = [-10.0, -20.0, 100.0 + 2.5 * k]
        ds.PixelSpacing = [0.8, 0.7]                    # between rows, between columns
        ds.SliceThickness = 2.5
        ds.InstanceNumber = count - k
        ds.RescaleSlope, ds.RescaleIntercept = 1, -1024
        ds.WindowCenter, ds.WindowWidth = 40, 400
        ds.OtherPatientIDs = "OLD-1122"
        ds.PatientAddress = "Via Roma 1, Monza"
        ds.ImageComments = "paziente Rossi collaborante"
        ds.AcquisitionDate = "20240305"
        ds.OperatorsName = "Verdi^Anna"
        # pixel value 1024 + 10 * slice + column: HU = 10 * k + column
        array = 1024 + 10 * k + np.tile(np.arange(columns), (rows, 1))
        set_pixels(ds, array, signed=True)
        if private:
            ds.add_new(0x00090010, "LO", "ACME PRIVATE")
            ds.add_new(0x00091001, "LO", "Rossi Mario secret")
        ds.add_new(0x60000010, "US", rows)               # an overlay group
        ds.add_new(0x60003000, "OW", b"\0" * (rows * columns // 8))
        if sops:
            reference = Dataset()
            reference.ReferencedSOPClassUID = CTImageStorage
            reference.ReferencedSOPInstanceUID = sops[0]
            ds.ReferencedImageSequence = Sequence([reference])
        sops.append(ds.SOPInstanceUID)
        path = folder / f"img_{(k * 7) % count:03d}.dcm"
        ds.save_as(path, enforce_file_format=True)
        paths.append(path)
    return paths


def mr_image(path: Path, monochrome1: bool = False) -> Path:
    ds = base_dataset(MRImageStorage, "MR", generate_uid(), generate_uid())
    ds.ImageOrientationPatient = [0, 1, 0, 0, 0, -1]          # sagittal
    ds.ImagePositionPatient = [0, 0, 0]
    ds.PixelSpacing = [1.0, 1.0]
    if monochrome1:
        ds.PhotometricInterpretation = "MONOCHROME1"
    set_pixels(ds, np.arange(16 * 20).reshape(16, 20), signed=False)
    ds.save_as(path, enforce_file_format=True)
    return path


def us_cine(path: Path, frames: int = 8, burned: str | None = None) -> Path:
    ds = base_dataset(UltrasoundMultiFrameImageStorage, "US", generate_uid(), generate_uid())
    ds.NumberOfFrames = frames
    ds.FrameTime = 40.0
    if burned is not None:
        ds.BurnedInAnnotation = burned
    ds.PhotometricInterpretation = "MONOCHROME2"
    cine = np.stack([np.roll(np.tile(np.arange(40, dtype=np.uint8) * 6, (30, 1)), f, axis=1) for f in range(frames)])
    set_pixels(ds, cine, signed=False, bits=8)
    ds.save_as(path, enforce_file_format=True)
    return path


def jpeg2000_file(path: Path) -> Path:
    from PIL import Image
    from pydicom.encaps import encapsulate

    pixels = (np.arange(24 * 32).reshape(24, 32) % 256).astype(np.uint8)
    buffer = io.BytesIO()
    Image.fromarray(pixels).save(buffer, format="JPEG2000", irreversible=False, no_jp2=True)
    ds = base_dataset(CTImageStorage, "CR", generate_uid(), generate_uid())
    set_pixels(ds, pixels, signed=False, bits=8)
    ds.PixelData = encapsulate([buffer.getvalue()])
    ds["PixelData"].VR = "OB"
    ds.file_meta.TransferSyntaxUID = JPEG2000Lossless
    ds.save_as(path, enforce_file_format=True)
    return path


def jpeg_ls_file(path: Path) -> Path:
    from pydicom.encaps import encapsulate

    ds = base_dataset(CTImageStorage, "CT", generate_uid(), generate_uid())
    set_pixels(ds, np.zeros((8, 8)), signed=False)
    ds.PixelData = encapsulate([b"\xff\xd8\xff\xf7not really jpeg-ls\xff\xd9"])
    ds["PixelData"].VR = "OB"
    ds.file_meta.TransferSyntaxUID = JPEGLSLossless
    ds.save_as(path, enforce_file_format=True)
    return path


def make_dicomdir(folder: Path, sources: list[Path]) -> Path:
    from pydicom.fileset import FileSet

    file_set = FileSet()
    for source in sources:
        file_set.add(pydicom.dcmread(source))
    file_set.write(folder)
    return folder / "DICOMDIR"


def make_context(services, conversation_id="medimaging", model_name="m"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name=model_name, services=services, emit=emit)


def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def assert_no_identifiers(text: str) -> None:
    for value in ("Rossi", "Mario", "PID-778899", "19600214", "ACC-55501", "San Gerardo", "Bianchi", "OLD-1122"):
        assert value not in text, value


# --------------------------------------------------------------------------- #
# Engine: detection, metadata, decoders
# --------------------------------------------------------------------------- #

def test_detection(tmp_path):
    from engine.formats.medical_imaging import is_dicom_file, is_medical_file

    paths = ct_series(tmp_path / "ct", 2)
    renamed = tmp_path / "IM0001"
    shutil.copy(paths[0], renamed)
    dictionary = tmp_path / "it_IT.dic"
    dictionary.write_text("12\ncasa\n")
    assert is_dicom_file(paths[0]) and is_dicom_file(renamed) and is_medical_file(renamed)
    assert not is_dicom_file(dictionary) and not is_medical_file(dictionary)
    note = tmp_path / "notes.txt"
    note.write_text("hello")
    assert not is_medical_file(note)


def test_metadata_hides_identifiers_unless_asked(tmp_path):
    from engine.formats.medical_imaging.dicom import describe_dataset, read_dataset

    ds = read_dataset(ct_series(tmp_path, 1)[0], 10 ** 9)
    hidden = "\n".join(describe_dataset(ds))
    assert "PatientName: present" in hidden and "PatientID: present" in hidden and "PatientBirthDate: present" in hidden
    assert_no_identifiers(hidden.replace("TORACE MDC Rossi", ""))
    assert "Modality CT (computed tomography)" in hidden and "sex M, age 064Y" in hidden
    assert "Image 24 x 32 pixels" in hidden and "pixel spacing 0.8 x 0.7 mm" in hidden and "axial plane" in hidden
    assert "Rescale: value x 1 + -1024 (Hounsfield units)" in hidden and "center 40, width 400" in hidden
    shown = "\n".join(describe_dataset(ds, show_identifiers=True))
    assert "PatientName: Rossi^Mario" in shown and "PatientID: PID-778899" in shown


def test_decoders_jpeg2000_decodes_and_jpeg_ls_is_explained(tmp_path):
    from engine.formats.medical_imaging import MedImagingError
    from engine.formats.medical_imaging.dicom import decode_frames, decoder_status, describe_dataset, read_dataset

    j2k = read_dataset(jpeg2000_file(tmp_path / "j2k.dcm"), 10 ** 9, pixels=True)
    frames = decode_frames(j2k, 10 ** 9)
    assert frames.shape == (1, 24, 32) and frames[0, 0, 5] == 5 and frames[0, 23, 31] == (24 * 32 - 1) % 256
    ls = read_dataset(jpeg_ls_file(tmp_path / "ls.dcm"), 10 ** 9, pixels=True)
    usable, why = decoder_status(str(ls.file_meta.TransferSyntaxUID))
    if usable:
        pytest.skip("a JPEG-LS decoder is installed here")
    assert "JPEG-LS Lossless" in why and "pylibjpeg" in why
    assert any("NOT decodable here" in line for line in describe_dataset(ls))
    with pytest.raises(MedImagingError, match="pixels not decoded"):
        decode_frames(ls, 10 ** 9)


def test_pixel_budget_checked_before_decoding(tmp_path):
    from engine.formats.medical_imaging import MedImagingError
    from engine.formats.medical_imaging.dicom import decode_frames, read_dataset

    ds = read_dataset(us_cine(tmp_path / "us.dcm"), 10 ** 9, pixels=True)
    with pytest.raises(MedImagingError, match="memory budget"):
        decode_frames(ds, 100)


# --------------------------------------------------------------------------- #
# Series -> volume, planes, windows
# --------------------------------------------------------------------------- #

def test_series_sorted_by_position_into_a_volume(tmp_path):
    from engine.formats.medical_imaging.series import collect, series_volume

    paths = ct_series(tmp_path / "ct", 6)
    collection = collect(paths[3], 10 ** 9, 100, same_series_only=True)
    series = collection.pick(None)
    assert len(series.images) == 6
    volume = series_volume(series, 10 ** 8, 10 ** 9)
    assert volume.data.shape == (24, 32, 6) and volume.units == "HU" and volume.modality == "CT"
    assert volume.spacing == pytest.approx((0.7, 0.8, 2.5))
    assert volume.orientation() == "LPS"
    # HU = 10 * slice + column, slice order by position (InstanceNumber was reversed)
    assert [float(volume.data[0, 0, k]) for k in range(6)] == [0, 10, 20, 30, 40, 50]
    assert any("ImagePositionPatient" in note for note in volume.notes)
    canonical = volume.canonical()
    assert canonical.orientation() == "RAS"
    image, row_mm, col_mm = canonical.plane("axial", 2)
    assert image.shape == (32, 24) and (row_mm, col_mm) == pytest.approx((0.8, 0.7))
    coronal, row_mm, col_mm = canonical.plane("coronal")
    assert coronal.shape == (6, 24) and row_mm == pytest.approx(2.5)
    # superior at the top of the coronal image: the last slice (HU 50 + column) in row 0
    assert float(coronal[0].min()) == 50 and float(coronal[-1].min()) == 0
    sagittal, _, _ = canonical.plane("sagittal")
    assert sagittal.shape == (6, 32)
    stats = canonical.stats()
    assert stats["min"] == 0 and stats["max"] == 73


def test_window_presets_file_and_inversion():
    from engine.formats.medical_imaging.render import apply_window, choose_window, presets_for

    image = np.array([[-1000.0, 0.0, 40.0, 1000.0]])
    assert choose_window(image, "CT", (40, 400)).source == "from the file"
    lung = choose_window(image, "CT", (40, 400), "lung")
    assert (lung.center, lung.width) == (-600, 1500)
    given = choose_window(image, "CT", None, "lung", 0, 100)
    assert given.source == "given"
    assert choose_window(image, "MR", None).source == "auto"
    assert "bone" in presets_for("CT") and "bone" not in presets_for("MR") and "auto" in presets_for("US")
    brain = choose_window(image, "CT", None, "brain")
    out = apply_window(image, brain)
    assert out.tolist() == [[0, 0, 127, 255]]
    assert apply_window(image, brain, invert=True).tolist() == [[255, 255, 128, 0]]


def test_monochrome1_is_inverted_in_the_viewer(services, tmp_path):
    from engine.formats.medical_imaging.reading import open_target

    opened = open_target(mr_image(tmp_path / "cr.dcm", monochrome1=True), services.settings)
    assert opened.kind == "image" and opened.invert


def test_cine_frames_gif_and_mp4(services, tmp_path):
    from engine.tools.formats.medical_imaging import MedicalImageTool

    path = us_cine(tmp_path / "us.dcm")
    context = make_context(services)
    result = run(MedicalImageTool(), {"path": str(path), "action": "cine"}, context)
    assert result.ok, result.output
    assert result.output.startswith("CarlEgid is not a medical device")
    gif = next(f for f in result.files if f.suffix == ".gif")
    from PIL import Image

    with Image.open(gif) as image:
        assert image.n_frames == 8 and image.info["duration"] == 40
    if shutil.which("ffmpeg"):
        mp4 = [f for f in result.files if f.suffix == ".mp4"]
        assert mp4 and mp4[0].stat().st_size > 0, result.output
    else:
        assert "No MP4" in result.output
    described = run(MedicalImageTool(), {"path": str(path)}, context)
    assert "Cine: 8 frames, 40 ms per frame" in described.output
    assert "Burned-in text possible" in described.output


# --------------------------------------------------------------------------- #
# DICOMDIR
# --------------------------------------------------------------------------- #

def test_dicomdir_lists_studies_and_series(services, tmp_path):
    from engine.formats.medical_imaging.series import collect, describe_collection

    ct = ct_series(tmp_path / "src", 4, private=False)
    mr = mr_image(tmp_path / "src" / "mr.dcm")
    dicomdir = make_dicomdir(tmp_path / "cd", ct + [mr])
    collection = collect(dicomdir, 10 ** 9, 100)
    assert collection.source == "dicomdir" and len(collection.all_series()) == 2
    text = "\n".join(describe_collection(collection))
    assert "DICOMDIR: 5 DICOM files, 2 studies, 2 series" in text
    assert "1. #3 CT 'Assiale 2.5': 4 files" in text or "#3 CT 'Assiale 2.5': 4 files" in text
    # a folder holding the DICOMDIR is read through it
    assert collect(tmp_path / "cd", 10 ** 9, 100).source == "dicomdir"


def test_dicomdir_record_outside_the_cd_is_ignored(tmp_path):
    from engine.formats.medical_imaging.series import dicomdir_files

    ct = ct_series(tmp_path / "src", 2, private=False)
    dicomdir = make_dicomdir(tmp_path / "cd", ct)
    ds = pydicom.dcmread(dicomdir)
    images = [r for r in ds.DirectoryRecordSequence if r.DirectoryRecordType == "IMAGE"]
    images[0].ReferencedFileID = ["..", "src", ct[0].name]
    ds.save_as(dicomdir)
    files, _ = dicomdir_files(dicomdir, 10 ** 9, 100)
    root = (tmp_path / "cd").resolve()
    assert files and all(root in f.parents for f in files)
    assert len(files) <= 1


# --------------------------------------------------------------------------- #
# Anonymization, tag by tag
# --------------------------------------------------------------------------- #

def anonymized_copies(tmp_path, **options):
    from engine.formats.medical_imaging.anonymize import Options, anonymize

    sources = ct_series(tmp_path / "src", 3)
    report = anonymize(sources, tmp_path / "out", 10 ** 9, Options(**options))
    return sources, report


def test_anonymization_basic_profile_tag_by_tag(tmp_path):
    sources, report = anonymized_copies(tmp_path)
    assert len(report.written) == 3 and not report.failed and not report.residues, report
    originals = [pydicom.dcmread(p) for p in sources]
    copies = [pydicom.dcmread(p) for p in report.written]
    for copy in copies:
        assert copy.PatientName == "Anonymous^1" and copy.PatientID == "ANON0001"
        assert copy.PatientBirthDate == "" and copy.PatientSex == ""
        for removed in ("PatientAge", "OtherPatientIDs", "PatientAddress", "InstitutionName", "ImageComments",
                        "AcquisitionDate", "OperatorsName", "StudyDescription", "SeriesDescription"):
            assert removed not in copy, removed
        assert copy.AccessionNumber == "" and copy.ReferringPhysicianName == ""
        assert copy.StudyDate == "19000101" and copy.StudyTime == "000000" and copy.StudyID == "ANON"
        assert not any(element.tag.is_private for element in copy.iterall())
        assert not any(0x6000 <= element.tag.group <= 0x601E for element in copy)
        assert copy.PatientIdentityRemoved == "YES" and copy.LongitudinalTemporalInformationModified == "REMOVED"
        assert copy.DeidentificationMethodCodeSequence[0].CodeValue == "113100"
        assert copy.file_meta.MediaStorageSOPInstanceUID == copy.SOPInstanceUID
        assert copy.SOPClassUID == CTImageStorage and copy.Manufacturer == "ACME"      # kept
        assert copy.Rows == 32 and copy.InstanceNumber in (1, 2, 3)
    assert copies[0].PixelData == originals[0].PixelData
    # UIDs: new, and consistent across the files and their references
    assert {c.StudyInstanceUID for c in copies} == {copies[0].StudyInstanceUID}
    assert copies[0].StudyInstanceUID != originals[0].StudyInstanceUID
    assert copies[0].FrameOfReferenceUID != originals[0].FrameOfReferenceUID
    assert {c.SeriesInstanceUID for c in copies} != {o.SeriesInstanceUID for o in originals}
    referenced = {c.ReferencedImageSequence[0].ReferencedSOPInstanceUID for c in copies if "ReferencedImageSequence" in c}
    assert referenced == {copies[0].SOPInstanceUID}
    assert copies[1].ReferencedImageSequence[0].ReferencedSOPClassUID == CTImageStorage
    # the raw bytes hold nothing of the originals
    for path in report.written:
        data = path.read_bytes()
        for value in (b"Rossi", b"PID-778899", b"19600214", b"San Gerardo", b"OLD-1122", b"Verdi", b"secret"):
            assert value not in data
    # originals untouched
    assert pydicom.dcmread(sources[0]).PatientName == "Rossi^Mario"


def test_anonymization_options_and_patients(tmp_path):
    from engine.formats.medical_imaging.anonymize import Options, anonymize

    sources, report = anonymized_copies(tmp_path, keep_patient_characteristics=True, keep_dates=True)
    copy = pydicom.dcmread(report.written[0])
    assert copy.PatientSex == "M" and copy.PatientAge == "064Y" and copy.StudyDate == "20240305"
    assert copy.AcquisitionDate == "20240305" and copy.PatientBirthDate == ""
    assert {item.CodeValue for item in copy.DeidentificationMethodCodeSequence} == {"113100", "113106", "113108"}
    assert copy.LongitudinalTemporalInformationModified == "UNMODIFIED"
    # two patients: two numbers
    other = mr_image(tmp_path / "mr.dcm")
    ds = pydicom.dcmread(other)
    ds.PatientName, ds.PatientID = "Neri^Gino", "PID-2"
    ds.save_as(other)
    two = anonymize([sources[0], other], tmp_path / "two", 10 ** 9, Options())
    names = sorted(str(pydicom.dcmread(p).PatientName) for p in two.written)
    assert names == ["Anonymous^1", "Anonymous^2"]
    with pytest.raises(Exception, match="never overwritten"):
        anonymize([sources[0]], tmp_path / "two", 10 ** 9, Options())


def test_burned_in_warnings_and_mask_regions(tmp_path):
    from engine.formats.medical_imaging.anonymize import Options, anonymize

    burned = us_cine(tmp_path / "burned.dcm", burned="YES")
    report = anonymize([burned], tmp_path / "plain", 10 ** 9, Options())
    assert report.burned_in and "BURNED-IN ANNOTATION" in report.burned_in[0]
    unknown = us_cine(tmp_path / "unknown.dcm")
    assert "Burned-in text possible" in anonymize([unknown], tmp_path / "u", 10 ** 9, Options()).burned_in[0]
    clean = us_cine(tmp_path / "clean.dcm", burned="NO")
    assert not anonymize([clean], tmp_path / "c", 10 ** 9, Options()).burned_in
    masked = anonymize([burned], tmp_path / "masked", 10 ** 9, Options(mask_regions=[(0, 0, 10, 5)]))
    assert not masked.burned_in and not masked.failed
    copy = pydicom.dcmread(masked.written[0])
    frames = copy.pixel_array
    assert frames.shape == (8, 30, 40) and int(frames[:, :5, :10].max()) == int(frames.min())
    assert int(frames[:, 10:, 20:].max()) > 0 and copy.BurnedInAnnotation == "NO"
    assert "113101" in {item.CodeValue for item in copy.DeidentificationMethodCodeSequence}


def test_anonymized_dicomdir_is_written(tmp_path):
    from engine.formats.medical_imaging.anonymize import Options, anonymize
    from engine.formats.medical_imaging.series import collect

    sources = ct_series(tmp_path / "src", 3, private=False)
    report = anonymize(sources, tmp_path / "out", 10 ** 9, Options(), dicomdir=True)
    assert report.dicomdir is not None and report.dicomdir.is_file() and not report.residues, report
    assert b"Rossi" not in report.dicomdir.read_bytes()
    collection = collect(report.dicomdir, 10 ** 9, 100)
    assert len(collection.all_series()) == 1 and len(collection.all_series()[0].images) == 3


# --------------------------------------------------------------------------- #
# Tools
# --------------------------------------------------------------------------- #

def test_inspect_file_and_summarize_describe_without_identifiers(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    paths = ct_series(tmp_path / "ct", 5)
    context = make_context(services)
    for tool in (InspectFileTool(), SummarizeDocumentTool()):
        result = run(tool, {"path": str(paths[0])}, context)
        assert result.ok, result.output
        assert result.output.startswith("CarlEgid is not a medical device and does not give diagnoses")
        assert "Health data: it stays on this computer" in result.output
        assert "Series of 5 files in this folder" in result.output and "Volume 24 x 32 x 5 voxels" in result.output
        assert "PatientName: present" in result.output
        assert_no_identifiers(result.output.replace("TORACE MDC Rossi", ""))
        assert any(f.suffix == ".png" for f in result.files)
        assert result.preview["preview_kind"] == "medimage" and result.preview["kind"] == "volume"
        assert result.preview["counts"] == {"axial": 5, "coronal": 32, "sagittal": 24}
    from engine.formats.medical_imaging.health import chat_has_health_data

    assert chat_has_health_data(services.settings, "medimaging")


def test_medical_image_slices_and_identifiers_on_request(services, tmp_path):
    from engine.tools.formats.medical_imaging import MedicalImageTool

    paths = ct_series(tmp_path / "ct", 6)
    context = make_context(services)
    sliced = run(MedicalImageTool(), {"path": str(tmp_path / "ct"), "action": "slices", "plane": "all", "count": 3,
                                      "window": "lung"}, context)
    assert sliced.ok, sliced.output
    assert "window lung: center -600, width 1500" in sliced.output
    assert len(sliced.files) == 3 and all(f.suffix == ".png" for f in sliced.files)
    one = run(MedicalImageTool(), {"path": str(paths[0]), "action": "slices", "slices": [2], "center": 0, "width": 100},
              context)
    assert "axial: slices 2 of 6" in one.output and "window given" in one.output
    bad = run(MedicalImageTool(), {"path": str(paths[0]), "action": "slices", "slices": [9]}, context)
    assert not bad.ok and "go from 1 to 6" in bad.output
    shown = run(MedicalImageTool(), {"path": str(paths[0]), "show_identifiers": True}, context)
    assert "PatientName: Rossi^Mario" in shown.output
    hidden = run(MedicalImageTool(), {"path": str(paths[0]), "show_identifiers": "false"}, context)
    assert hidden.ok and "Rossi^Mario" not in hidden.output            # a "false" string never reveals them
    services.settings.medimaging.open_canvas = False
    plain = run(MedicalImageTool(), {"path": str(paths[0])}, context)
    assert plain.ok and plain.preview is None


def test_tools_refuse_a_remote_chat_model(services, tmp_path):
    from engine.formats.medical_imaging.health import remote_chat_model
    from engine.tools.formats.medical_imaging import AnonymizeDicomTool, MedicalImageTool

    path = ct_series(tmp_path / "ct", 2)[0]
    cloud = make_context(services, model_name="gpt-oss:120b-cloud")
    for tool in (MedicalImageTool(), AnonymizeDicomTool()):
        result = run(tool, {"path": str(path)}, cloud)
        assert not result.ok and "Ollama cloud model" in result.output
        assert "Rossi" not in result.output and "Volume" not in result.output
    assert remote_chat_model(services.settings, "qwen3:8b") == ""
    services.settings.ollama.base_url = "https://ollama.example.com"
    assert "not on this computer" in remote_chat_model(services.settings, "qwen3:8b")
    services.settings.ollama.base_url = "http://192.168.1.20:11434"
    assert remote_chat_model(services.settings, "qwen3:8b") == ""


def test_anonymize_tool_writes_verified_copies_and_a_zip(services, tmp_path):
    import zipfile

    from engine.tools.formats.medical_imaging import AnonymizeDicomTool

    ct_series(tmp_path / "ROSSI_MARIO", 3)
    us_cine(tmp_path / "ROSSI_MARIO" / "us.dcm")
    context = make_context(services)
    result = run(AnonymizeDicomTool(), {"path": str(tmp_path / "ROSSI_MARIO")}, context)
    assert result.ok, result.output
    assert result.output.startswith("CarlEgid is not a medical device")
    assert "4 of 4 files written" in result.output and "Verified: no original identifier" in result.output
    assert "WARNING - burned-in text" in result.output
    archive = result.files[0]
    assert archive.suffix == ".zip" and "ROSSI" not in archive.name
    with zipfile.ZipFile(archive) as handle:
        names = handle.namelist()
        assert len(names) == 4 and all("ROSSI" not in n for n in names)
        assert all(b"Rossi" not in handle.read(n) for n in names)
    second = run(AnonymizeDicomTool(), {"path": str(tmp_path / "ROSSI_MARIO"), "name": "share"}, context)
    assert second.ok and "share" in second.output
    strings = run(AnonymizeDicomTool(), {"path": str(tmp_path / "ROSSI_MARIO"), "keep_dates": "false",
                                         "keep_patient_characteristics": "no"}, context)
    assert strings.ok and "dates removed or replaced" in strings.output
    assert "patient characteristics kept" not in strings.output
    bad = run(AnonymizeDicomTool(), {"path": str(tmp_path / "ROSSI_MARIO"), "mask_regions": [{"x": 1}]}, context)
    assert not bad.ok and "mask_regions" in bad.output


def test_registered_and_policies(services):
    for name in ("medical_image", "anonymize_dicom"):
        tool = services.tools.get(name)
        assert tool is not None
        assert services.permissions.policy_for(name) == "auto"
    assert "NOT a medical device" in services.tools.get("medical_image").description


# --------------------------------------------------------------------------- #
# Health data and expert calls
# --------------------------------------------------------------------------- #

class Permissions:
    def __init__(self, answer):
        self.answer, self.requests = answer, []

    async def request(self, conversation_id, tool, arguments, summary, emit, always_ask=False, **extra):
        self.requests.append({"arguments": arguments, "summary": summary, "always_ask": always_ask})
        return self.answer


def expert_session(services, conversation_id, approval, answer=True):
    from engine.agents.strategy.expert_call import ExpertSession

    agent = services.settings.agent
    agent.expert_endpoint, agent.expert_model = "http://127.0.0.1:9999/v1", "big"
    agent.expert_calls_approval = approval
    services.permissions = Permissions(answer)
    sent = []

    async def emit(event):
        return None

    async def transport(endpoint, model, key, messages, timeout):
        sent.append(messages)
        return "advice"

    session = ExpertSession(services, conversation_id, "fix it", emit)
    session.transport = transport
    return session, sent


def test_expert_call_of_a_chat_with_health_data_always_asks_with_a_warning(services):
    services.settings.medimaging.remote_calls = "ask"   # the dialog mode, written on purpose (default: refuse)
    from engine.formats.medical_imaging.health import mark_chat
    # unmarked chat, approval auto: sent without a dialog (unchanged behaviour)
    session, sent = expert_session(services, "plain-chat", "auto")
    assert asyncio.run(session.ask("failure", "x", "the code fails")) == "advice"
    assert len(sent) == 1 and services.permissions.requests == []
    # marked chat, approval auto: the dialog appears, with the warning
    mark_chat(services.settings, "health-chat")
    session, sent = expert_session(services, "health-chat", "auto", answer=False)
    assert asyncio.run(session.ask("failure", "x", "the code fails")) == ""
    assert sent == [] and len(services.permissions.requests) == 1
    request = services.permissions.requests[0]
    assert request["summary"].startswith("HEALTH DATA WARNING") and request["always_ask"]
    assert request["arguments"]["health_data"] is True
    session, sent = expert_session(services, "health-chat", "auto", answer=True)
    assert asyncio.run(session.ask("failure", "x", "the code fails")) == "advice" and len(sent) == 1
    # a payload carrying the medical notice, in an unmarked chat: asked too
    session, sent = expert_session(services, "other-chat", "auto", answer=False)
    assert asyncio.run(session.ask("failure", "x", "CarlEgid is not a medical device and does not give diagnoses")) == ""
    assert sent == [] and services.permissions.requests


def test_expert_call_refused_with_remote_calls_refuse(services, tmp_path):
    from engine.formats.medical_imaging.health import mark_chat

    mark_chat(services.settings, "refused-chat")
    services.settings.medimaging.remote_calls = "refuse"
    session, sent = expert_session(services, "refused-chat", "ask", answer=True)
    assert asyncio.run(session.ask("failure", "x", "payload")) == ""
    assert sent == [] and services.permissions.requests == []
    log = (Path(services.settings.paths.data_dir) / "expert_calls.jsonl").read_text()
    assert '"refused": "health_data"' in log and "payload" not in json.loads(log.splitlines()[-1]).get("messages", "")
    services.settings.medimaging.remote_calls = "whatever"            # unknown values refuse
    session, sent = expert_session(services, "refused-chat", "ask", answer=True)
    assert asyncio.run(session.ask("failure", "x", "payload")) == "" and sent == []


def test_health_marks_survive_a_restart(services):
    from engine.formats.medical_imaging.health import chat_has_health_data, mark_chat
    from engine.security.privacy import sensitive

    chat = services.conversations.create_conversation(model="m")["id"]
    mark_chat(services.settings, chat)
    with sensitive._lock:
        sensitive._memory.clear()                       # a restart: only the database remembers
    assert chat_has_health_data(services.settings, chat)
    assert not chat_has_health_data(services.settings, "never-chat")


# --------------------------------------------------------------------------- #
# Upload description and the viewer route
# --------------------------------------------------------------------------- #

def test_upload_description_without_identifiers(services, tmp_path):
    from engine.api.routes.files.files import describe_medical_upload
    from engine.formats.medical_imaging.health import chat_has_health_data

    data = ct_series(tmp_path, 1)[0].read_bytes()
    info = services.files.save_bytes("upload-med", "exam.dcm", data)
    described = asyncio.run(describe_medical_upload(services, info))
    text = described["description"]
    assert text.startswith("DICOM CT (computed tomography), 24 x 32") and "identifiers present (hidden)" in text
    assert_no_identifiers(text)
    assert chat_has_health_data(services.settings, "upload-med")
    services.settings.medimaging.describe_attachments = False
    again = services.files.save_bytes("upload-med", "exam2.dcm", data)
    assert asyncio.run(describe_medical_upload(services, again))["description"] is None
    other = services.files.save_bytes("upload-other", "notes.txt", b"plain")
    assert asyncio.run(describe_medical_upload(services, other))["description"] is None


def test_slice_route_owner_only(isolated_settings, tmp_path):
    from fastapi.testclient import TestClient

    from engine.main import create_app
    from engine.formats.medical_imaging.reading import open_target
    from engine.formats.medical_imaging.viewer import store

    paths = ct_series(tmp_path / "ct", 4)
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        def register(name):
            token = client.post("/api/auth/register", json={"username": name, "password": "segreta123-test-passphrase",
                                                            "display_name": name}).json()["token"]
            return {"Authorization": f"Bearer {token}"}

        owner, other = register("anna"), register("bruno")
        chat = client.post("/api/conversations", json={}, headers=owner).json()
        opened = open_target(paths[0], isolated_settings)
        fields = store(isolated_settings, chat["id"], "ct", volume=opened.volume)
        token = fields["token"]
        info = client.get(f"/api/medimaging/volumes/{token}", headers=owner)
        assert info.status_code == 200 and info.json()["counts"]["axial"] == 4
        assert "conversation_id" not in info.json() and "not a medical device" in info.json()["notice"]
        png = client.get(f"/api/medimaging/volumes/{token}/slice.png?plane=coronal&index=3&preset=bone", headers=owner)
        assert png.status_code == 200 and png.content[:8] == b"\x89PNG\r\n\x1a\n"
        assert png.headers["x-window-center"] == "400" and png.headers["cache-control"] == "private, no-store"
        assert client.get(f"/api/medimaging/volumes/{token}", headers=other).status_code == 404
        assert client.get(f"/api/medimaging/volumes/{token}/slice.png", headers=other).status_code == 404
        assert client.get(f"/api/medimaging/volumes/{token}").status_code == 404
        assert client.get("/api/medimaging/volumes/../../etc", headers=owner).status_code == 404
        assert client.get(f"/api/medimaging/volumes/{'0' * 32}", headers=owner).status_code == 404
        cache = next(Path(isolated_settings.paths.data_dir).rglob(f"media/cache/medimaging/{token}.npy"))  # its home
        assert oct(cache.stat().st_mode & 0o777) == "0o600"


# --------------------------------------------------------------------------- #
# Tool selection and a ChatRunner turn
# --------------------------------------------------------------------------- #

class SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text, conversation_id=None):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id=conversation_id))


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?",
                                  "summarize this pdf report", "fix the failing test in parser.py",
                                  "anonymize this log file", "show me pet images", "the CT of the code"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.tools.framework.registry import ToolRegistry, default_tools

    names = {"medical_image", "anonymize_dicom"}
    with_tools = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name not in names]), text, "c1")
    assert not names & {t.name for t in with_tools}
    assert json.dumps([t.schema() for t in with_tools]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["open the DICOM files of my CT scan", "apri la TAC del cd", "show exam.dcm",
                                  "leggi brain.nii.gz", "risonanza magnetica del ginocchio", "un'ecografia in dicom",
                                  "anonimizza gli esami del paziente", "anonymize the patient's MRI study",
                                  "IRM du genou", "МРТ головы", "磁共振图像", "volume.nrrd", "image.mha"])
def test_medical_requests_get_the_tools(text):
    from engine.tools.framework.registry import ToolRegistry

    names = [t.name for t in selected(ToolRegistry(), text)]
    assert "medical_image" in names and "anonymize_dicom" in names and "inspect_file" in names


def test_chat_turn_reads_a_series_then_anonymizes(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    folder = tmp_path / "exam"
    ct_series(folder, 4)
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("medical_image"), services.tools.get("anonymize_dicom")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("medical_image", path=str(folder)),
                        {"message": {"content": "A CT series of 4 slices; not for diagnosis."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en", message="Show me this CT exam")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        fake.scripts = [call("anonymize_dicom", path=str(folder)),
                        {"message": {"content": "Anonymized copies written."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en", message="Anonymize it to share it")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    assert any(e["type"] == "preview" and e["preview"]["preview_kind"] == "medimage" for e in first)
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert tool_messages[0]["content"].startswith("CarlEgid is not a medical device")
    assert "Anonymized copies: 4 of 4 files" in tool_messages[1]["content"]
    for message in tool_messages:
        assert_no_identifiers(message["content"].replace("TORACE MDC Rossi", ""))
    second_request = fake.calls[-2]
    assert not any("Rossi^Mario" in str(m.get("content")) for m in second_request)


# --------------------------------------------------------------------------- #
# Settings and interface
# --------------------------------------------------------------------------- #

def test_settings_defaults():
    from engine.core.settings import MedImagingSettings, get_settings

    defaults = MedImagingSettings()
    assert (defaults.describe_attachments, defaults.open_canvas, defaults.remote_calls) == (True, True, "refuse")
    assert get_settings().medimaging.remote_calls in ("ask", "refuse")


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
JS = Path(__file__).resolve().parents[4] / "interface" / "js" / "components"


@needs_node
def test_canvas_knows_the_slice_viewer():
    for name in ("medimage_view.js", "code_canvas.js"):
        subprocess.run(["node", "--check", str(JS / name)], check=True)
    assert 'preview_kind === "medimage"' in (JS / "code_canvas.js").read_text()
    view = (JS / "medimage_view.js").read_text()
    for needle in ("/api/medimaging/volumes/", "not a medical device", "URL.createObjectURL", 'type: "range"'):
        assert needle in view
