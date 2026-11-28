"""
Review round 10, engine/formats/medical_imaging: anonymization keeps DICOM-registered UIDs inside multi-valued attributes and
removes unknown public elements, the StudyID is an identifier, damaged headers (NRRD / MetaImage / enhanced
functional groups) are MedImagingError, and the viewer cache eviction tolerates a file already removed.
"""

from __future__ import annotations

import numpy as np
import pytest
from pydicom.dataset import Dataset

from engine.formats.medical_imaging import MedImagingError
from engine.formats.medical_imaging.anonymize import Anonymizer
from engine.formats.medical_imaging.dicom import describe_dataset, rescale
from engine.formats.medical_imaging.volumes import read_volume


def test_registered_uids_survive_in_multi_valued_attributes():
    ds = Dataset()
    ds.PatientName, ds.PatientID = "Rossi^Mario", "PID-1"
    ds.add_new((0x0008, 0x0014), "UI", ["1.2.840.10008.1.2.1", "1.2.3.4.5"])      # InstanceCreatorUID: U
    Anonymizer().clean(ds)
    values = list(ds[(0x0008, 0x0014)].value)
    assert values[0] == "1.2.840.10008.1.2.1" and values[1] != "1.2.3.4.5"


def test_unknown_public_elements_are_removed():
    ds = Dataset()
    ds.PatientName = "Rossi^Mario"
    ds.add_new((0x0020, 0x9FF0), "UN", b"Rossi Mario 1960")
    Anonymizer().clean(ds)
    assert (0x0020, 0x9FF0) not in ds


def test_station_and_retrieve_ae_titles_are_removed():
    """Review 2026-10-29: StationAETitle (0008,0055) and RetrieveAETitle (0008,0054) name the device and the site."""
    ds = Dataset()
    ds.PatientName, ds.StationAETitle, ds.RetrieveAETitle = "Rossi^Mario", "CT_ROSSI_HOSP", "PACS_ASL_X"
    Anonymizer().clean(ds)
    assert "StationAETitle" not in ds and "RetrieveAETitle" not in ds


def test_study_id_is_hidden_unless_asked():
    ds = Dataset()
    ds.Modality, ds.StudyID, ds.StudyDescription = "CT", "S77-PRIVATE", "Torace"
    hidden = "\n".join(describe_dataset(ds))
    assert "S77-PRIVATE" not in hidden and "StudyID: present" in hidden and "Torace" in hidden
    assert "S77-PRIVATE" in "\n".join(describe_dataset(ds, show_identifiers=True))


def test_damaged_functional_group_rescale_is_identity():
    ds = Dataset()
    group, transform = Dataset(), Dataset()
    transform.add_new((0x0028, 0x1053), "LO", "not-a-number")                       # RescaleSlope, wrong VR
    transform.add_new((0x0028, 0x1052), "LO", "x")
    group.PixelValueTransformationSequence = [transform]
    ds.SharedFunctionalGroupsSequence = [group]
    assert rescale(ds) == (1.0, 0.0)


@pytest.mark.parametrize("header", [
    b"NRRD0004\ntype: short\ndimension: 3\nsizes: 4 -4 2\nencoding: raw\n\n",
    b"NRRD0004\ntype: short\ndimension: 3\nsizes: 4 4 2\nencoding: raw\nbyte skip: abc\n\n",
])
def test_damaged_nrrd_headers_are_refused(tmp_path, header):
    path = tmp_path / "v.nrrd"
    path.write_bytes(header + b"\0" * 64)
    with pytest.raises(MedImagingError):
        read_volume(path, 10_000_000, 10_000_000)


def test_damaged_metaimage_spacing_is_refused(tmp_path):
    path = tmp_path / "v.mha"
    path.write_bytes(b"NDims = 3\nDimSize = 2 2 2\nElementType = MET_UCHAR\nElementSpacing = 1 x 1\n"
                     b"ElementDataFile = LOCAL\n" + bytes(8))
    with pytest.raises(MedImagingError):
        read_volume(path, 10_000_000, 10_000_000)


def test_eviction_skips_files_already_removed(tmp_path, monkeypatch):
    from engine.formats.medical_imaging import viewer

    for name in ("a" * 32, "b" * 32):
        np.save(tmp_path / f"{name}.npy", np.zeros(1000, np.uint8))
    original = viewer.Path.stat
    gone = tmp_path / f"{'a' * 32}.npy"

    def flaky(self, *args, **kwargs):
        if self == gone:
            raise FileNotFoundError(self)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(viewer.Path, "stat", flaky)
    viewer._evict(tmp_path, 0, keep="c" * 32)
    monkeypatch.setattr(viewer.Path, "stat", original)
    assert not (tmp_path / f"{'b' * 32}.npy").exists()


def test_deidentification_method_values_fit_the_lo_limit():
    from engine.formats.medical_imaging.anonymize import Options

    ds = Dataset()
    ds.PatientName = "Rossi^Mario"
    Anonymizer(Options(keep_patient_characteristics=True, keep_dates=True, mask_regions=[(0, 0, 1, 1)]))._mark(ds)
    values = list(ds.DeidentificationMethod)
    assert len(values) == 4 and all(len(value) <= 64 for value in values)


# --------------------------------------------------------------------------- review 2026-10-29

def _secondary_capture(path, *, rgb=True, planar=0, ybr=False, instance=1, series=None, thickness=None):
    from pydicom.dataset import FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian, generate_uid

    ds, meta = Dataset(), FileMetaDataset()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.7" if rgb else "1.2.840.10008.5.1.4.1.1.4"
    meta.MediaStorageSOPInstanceUID = generate_uid()
    ds.file_meta, ds.SOPClassUID, ds.SOPInstanceUID = meta, meta.MediaStorageSOPClassUID, meta.MediaStorageSOPInstanceUID
    ds.PatientName, ds.PatientID, ds.Modality = "Rossi^Mario", "12345", "OT" if rgb else "MR"
    ds.StudyInstanceUID, ds.SeriesInstanceUID = generate_uid(), series or generate_uid()
    ds.Rows = ds.Columns = 4
    ds.BitsAllocated = ds.BitsStored = 8 if rgb else 16
    ds.HighBit, ds.PixelRepresentation = ds.BitsStored - 1, 0
    if rgb:
        ds.SamplesPerPixel, ds.PlanarConfiguration = 3, planar
        ds.PhotometricInterpretation = "YBR_FULL" if ybr else "RGB"
        pixels = np.zeros((4, 4, 3), np.uint8)
        pixels[...] = (100, 128, 128) if ybr else (200, 50, 10)
        ds.PixelData = pixels.transpose(2, 0, 1).tobytes() if planar else pixels.tobytes()
    else:
        ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, "MONOCHROME2"
        ds.InstanceNumber, ds.PixelSpacing = instance, [0.5, 0.5]
        if thickness:
            ds.SliceThickness = thickness
        ds.PixelData = np.full((4, 4), instance, np.uint16).tobytes()
    ds.save_as(path, enforce_file_format=True)
    return path


@pytest.mark.parametrize("planar, ybr", [(1, False), (0, True)])
def test_masked_colour_image_keeps_its_colours_and_layout(tmp_path, planar, ybr):
    import pydicom

    from engine.formats.medical_imaging.anonymize import Options

    source = _secondary_capture(tmp_path / "in.dcm", planar=planar, ybr=ybr)
    expected = pydicom.dcmread(source).pixel_array[1, 1].tolist()
    ds, _warning = Anonymizer(Options(mask_regions=[(0, 0, 1, 1)])).anonymize_file(source, 10 ** 8)
    ds.save_as(tmp_path / "out.dcm", enforce_file_format=True)
    out = pydicom.dcmread(tmp_path / "out.dcm")
    assert out.PlanarConfiguration == 0 and out.PhotometricInterpretation == "RGB"
    assert out.pixel_array[1, 1].tolist() == expected                      # outside the mask: unchanged


def test_mask_of_a_compressed_file_keeps_the_remapped_instance_uid(tmp_path):
    import pydicom
    from pydicom.uid import RLELossless

    from engine.formats.medical_imaging.anonymize import Options

    source = _secondary_capture(tmp_path / "in.dcm", rgb=False)
    compressed = pydicom.dcmread(source)
    compressed.compress(RLELossless)
    compressed.save_as(source, enforce_file_format=True)
    anonymizer = Anonymizer(Options(mask_regions=[(0, 0, 1, 1)]))
    ds, _warning = anonymizer.anonymize_file(source, 10 ** 8)
    assert ds.SOPInstanceUID == anonymizer.uid_map[compressed.SOPInstanceUID]
    assert ds.file_meta.MediaStorageSOPInstanceUID == ds.SOPInstanceUID


def test_trial_and_alternative_calendar_identifiers_are_removed_and_checked():
    from pydicom.sequence import Sequence

    ds = Dataset()
    ds.PatientName, ds.PatientID = "Rossi^Mario", "12345"
    ds.PatientBirthDateInAlternativeCalendar, ds.ClinicalTrialSubjectID = "1960-03-04", "SUBJ-77"
    ds.ClinicalTrialSiteName, ds.ScheduledProcedureStepID, ds.ClinicalTrialSponsorName = "Ospedale X", "SPS999", "Pharma"
    for keyword in ("IssuerOfAccessionNumberSequence", "ReferencedPatientPhotoSequence"):
        item = Dataset()
        item.LocalNamespaceEntityID = "ASL-HOSP"
        setattr(ds, keyword, Sequence([item]))
    inner = Dataset()
    inner.AccessionNumber = "ACC-NESTED"
    ds.ReferencedImageSequence = Sequence([inner])
    anonymizer = Anonymizer()
    anonymizer.clean(ds)
    for keyword in ("PatientBirthDateInAlternativeCalendar", "ScheduledProcedureStepID",
                    "IssuerOfAccessionNumberSequence", "ReferencedPatientPhotoSequence"):
        assert keyword not in ds
    assert ds.ClinicalTrialSubjectID is None and ds.ClinicalTrialSiteName is None
    assert ds.ClinicalTrialSponsorName == "ANONYMIZED"
    assert {"SUBJ-77", "SPS999", "ASL-HOSP", "ACC-NESTED", "1960-03-04"} <= anonymizer.originals   # verify() looks


def test_series_sorted_by_instance_number_uses_the_declared_spacing(tmp_path):
    from pydicom.uid import generate_uid

    from engine.formats.medical_imaging.series import collect, series_volume

    series = generate_uid()
    for n in range(1, 5):
        _secondary_capture(tmp_path / f"i{n}.dcm", rgb=False, instance=n, series=series, thickness=5)
    volume = series_volume(collect(tmp_path, 10 ** 8, 100).pick(None), 10 ** 8, 10 ** 8)
    assert volume.spacing[2] == pytest.approx(5.0)
    assert any("5 mm from SliceThickness" in note for note in volume.notes)


def test_metaimage_transform_matrix_rows_are_the_axes(tmp_path):
    # ITK itkMetaImageIO: SetDirection(ii, TransformMatrix[ii * n + jj]): axis 0 here points along +y
    path = tmp_path / "rot.mha"
    data = np.zeros((2, 3, 4), np.int16)
    header = ["ObjectType = Image", "NDims = 3", "BinaryData = True", "BinaryDataByteOrderMSB = False",
              "CompressedData = False", "TransformMatrix = 0 1 0 -1 0 0 0 0 1", "Offset = 0 0 0",
              "ElementSpacing = 1 2 3", "DimSize = 2 3 4", "ElementType = MET_SHORT", "ElementDataFile = LOCAL"]
    path.write_bytes(("\n".join(header) + "\n").encode() + data.tobytes(order="F"))
    volume = read_volume(path, 10 ** 8, 10 ** 9)[0]
    lps = np.diag([-1.0, -1.0, 1.0]) @ volume.affine[:3, :3]                 # back from RAS
    assert lps[:, 0].tolist() == [0.0, 1.0, 0.0] and lps[:, 1].tolist() == [-2.0, 0.0, 0.0]
