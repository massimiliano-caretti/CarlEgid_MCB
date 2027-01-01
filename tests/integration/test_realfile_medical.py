"""
T43: medical files from real devices, anonymized and read by CarlEgid (engine/formats/medical_imaging).

The samples are the public ones the installed libraries ship, so nothing is downloaded and the checks run on any
machine with the engine's packages:
  pydicom/data/test_files    real CT / MR / US / RT / SR / waveform files (several transfer syntaxes: JPEG, JPEG-LS,
                             JPEG 2000, RLE, deflate, big endian, implicit VR), private tags and sequences, files with
                             no file meta, truncated and malformed ones; dicomdirtests/: a CD of three patients with
                             seven encodings of its DICOMDIR (big endian, implicit VR, no offsets, no patient records,
                             reordered, empty) and TINY_ALPHA, a 50-image CD
  nibabel/tests/data         NIfTI-1 / NIfTI-2 (.nii, .nii.gz, .hdr/.img pairs), an Analyze 7.5 pair, a CIFTI-2 matrix

Checks: every DICOM file goes through anonymize() and comes out clean by the DICOM PS3.15 Annex E basic profile on
every level of every sequence (no X attribute, Z empty, D the dummy, no person name, free text, date or private tag,
no curve / overlay group, every non-registered UID remapped with ONE mapping across the export, so a series and its
references stay consistent), with the pixel data byte-identical, or it is refused with a clear reason (never an
exception); each DICOMDIR encoding is opened as a CD, anonymized with a new DICOMDIR that opens again; the NIfTI
samples are read with nibabel's shape and affine. Found and fixed with these samples: files without file meta crashed
the writer, a DICOMDIR anonymized as an image kept its records and the patient-named folders, the byte search of
verify() failed clean copies (a short ID inside new UIDs, the software's ImplementationClassUID, a dummy equal to an
original "Anonymous"), a CIFTI-2 file failed with an AttributeError.
"""

from __future__ import annotations

import shutil
import warnings
from pathlib import Path

import numpy as np
import pytest

pydicom = pytest.importorskip("pydicom")
nibabel = pytest.importorskip("nibabel")

from engine.formats.medical_imaging import MedImagingError  # noqa: E402
from engine.formats.medical_imaging.anonymize import (  # noqa: E402
    BASIC_PROFILE, DUMMY_DATES, KEPT_UID_SUFFIXES, REGISTERED_UID_ROOT, Options, anonymize,
)
from engine.formats.medical_imaging.series import collect  # noqa: E402
from engine.formats.medical_imaging.volumes import read_volume  # noqa: E402

SAMPLES = Path(pydicom.data.__file__).parent / "test_files"
CD = SAMPLES / "dicomdirtests"
NIBABEL_DATA = Path(nibabel.__file__).parent / "tests" / "data"
MAX_BYTES = 10 ** 9
NOT_DICOM = {".txt", ".json", ".dump", ".icc", ".gz"}
DICOMDIR_VARIANTS = ["DICOMDIR", "DICOMDIR-bigEnd", "DICOMDIR-implicit", "DICOMDIR-nooffset", "DICOMDIR-nopatient",
                     "DICOMDIR-reordered"]
CD_PATIENT_FOLDERS = ("77654033", "98892001", "98892003")
# pydicom's synthetic fragments: a few tags and no SOP Class, not a stored instance
FRAGMENTS = {"empty_charset_LEI.dcm", "meta_missing_tsyntax.dcm", "nested_priv_SQ.dcm", "no_meta.dcm"}
CLEAR_REFUSALS = ("is a DICOMDIR", "has no SOP Class UID", "is not a DICOM file", "could not be read as DICOM",
                  "not written (")
PERSON_FREE_TEXT_VRS = ("LT", "ST", "UT")


def dicom_samples() -> list[Path]:
    return sorted(path for path in SAMPLES.rglob("*") if path.is_file() and path.suffix not in NOT_DICOM
                  and path.name != "README")


def is_dicomdir_file(path: Path) -> bool:
    return path.name.startswith("DICOMDIR")


def read(path: Path):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return pydicom.dcmread(path, force=True)


def kept_uid(element) -> bool:
    return (element.keyword or "").endswith(KEPT_UID_SUFFIXES)


def uid_values(element) -> list[str]:
    value = element.value
    values = value if isinstance(value, (list, tuple, pydicom.multival.MultiValue)) else [value]
    return [str(v).strip() for v in values if str(v or "").strip()]


def assert_basic_profile(copy, label: str) -> None:
    """Annex E on every level of the copy."""
    for element in copy.iterall():
        tag, keyword, vr = element.tag, element.keyword or "", element.VR
        where = f"{label}: {tag} {keyword}"
        assert not tag.is_private, where
        assert not (0x5000 <= tag.group <= 0x501E or 0x6000 <= tag.group <= 0x601E), f"{where}: curve / overlay"
        action = BASIC_PROFILE.get(keyword)
        if keyword.startswith("Deidentification") or keyword in ("PatientIdentityRemoved",
                                                                  "LongitudinalTemporalInformationModified"):
            continue
        if keyword in ("CodeValue", "CodeMeaning", "CodingSchemeDesignator"):
            continue
        assert action != "X", f"{where}: must be removed"
        if action == "Z":
            assert element.value in (None, "", []) or (vr == "SQ" and len(element.value) == 0), f"{where}: not empty"
        if action == "D":
            if keyword == "PatientName":
                assert str(element.value).startswith("Anonymous^"), where
            elif keyword == "PatientID":
                assert str(element.value).startswith("ANON"), where
            elif vr in DUMMY_DATES:
                assert str(element.value) == DUMMY_DATES[vr], where
        if vr == "PN" and keyword != "PatientName":
            assert not str(element.value or "").strip(), f"{where}: a person name is left"
        if vr in PERSON_FREE_TEXT_VRS:
            pytest.fail(f"{where}: free text is left")
        if vr in ("DA", "DT", "TM") and str(element.value or "").strip():
            assert str(element.value) == DUMMY_DATES[vr], f"{where}: a date / time is left"
    assert copy.PatientIdentityRemoved == "YES", label
    assert "113100" in [item.CodeValue for item in copy.DeidentificationMethodCodeSequence], label


def element_pairs(source, copy):
    """(source element, copy element) of the same tag, on every level the copy kept."""
    for element in copy:
        if element.tag not in source:
            continue
        original = source[element.tag]
        yield original, element
        if element.VR == "SQ" and original.VR == "SQ" and len(element.value or []) == len(original.value or []):
            for source_item, copy_item in zip(original.value, element.value):
                yield from element_pairs(source_item, copy_item)


def check_uids(source, copy, mapping: dict[str, str], label: str) -> None:
    """Every non-registered UID remapped, with ONE mapping across the export (references stay consistent)."""
    for original, element in element_pairs(source, copy):
        if element.VR != "UI" or kept_uid(element):
            continue
        for before, after in zip(uid_values(original), uid_values(element)):
            if before.startswith(REGISTERED_UID_ROOT):
                assert after == before, f"{label}: registered UID {element.keyword} changed"
                continue
            assert after != before, f"{label}: {element.keyword} kept its original UID"
            assert mapping.setdefault(before, after) == after, f"{label}: {element.keyword} remapped twice"


def numbered(written: list[Path]) -> dict[int, Path]:
    """The copies by source number (anonymize writes IMG<number>.dcm, number = position in the sources)."""
    return {int(path.stem[3:]): path for path in written}


def anonymized(sources: list[Path], target: Path, **options):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return anonymize(sources, target, MAX_BYTES, Options(**options))


# --------------------------------------------------------------------------- #
# Every file, alone
# --------------------------------------------------------------------------- #

SAMPLE_FILES = dicom_samples()


def test_the_samples_are_the_real_ones():
    assert len(SAMPLE_FILES) >= 150
    names = {path.name for path in SAMPLE_FILES}
    assert {"CT_small.dcm", "MR_small.dcm", "SC_rgb_rle_2frame.dcm", "JPEG2000.dcm", "priv_SQ.dcm",
            "waveform_ecg.dcm", "rtplan.dcm", "test-SR.dcm"} <= names


@pytest.mark.parametrize("source", SAMPLE_FILES, ids=lambda path: str(path.relative_to(SAMPLES)))
def test_every_sample_is_anonymized_clean_or_refused_clearly(source, tmp_path):
    report = anonymized([source], tmp_path / "out")
    if report.failed:
        assert not report.written, report
        assert any(reason in report.failed[0] for reason in CLEAR_REFUSALS), report.failed
        assert source.name in FRAGMENTS or is_dicomdir_file(source), f"refused: {report.failed}"
        return
    assert source.name not in FRAGMENTS and not is_dicomdir_file(source)
    assert len(report.written) == 1 and not report.residues, report
    copy, original = read(report.written[0]), read(source)
    assert_basic_profile(copy, source.name)
    check_uids(original, copy, {}, source.name)
    if "SOPInstanceUID" in copy:                                          # priv_SQ.dcm, UN_sequence.dcm have none
        assert copy.file_meta.MediaStorageSOPInstanceUID == copy.SOPInstanceUID
    for keyword in ("PixelData", "FloatPixelData", "DoubleFloatPixelData"):
        if keyword in original:
            assert copy[keyword].value == original[keyword].value, f"{keyword} changed"


def test_odd_files_are_refused_with_a_reason(tmp_path):
    report = anonymized([SAMPLES / name for name in sorted(FRAGMENTS)] + [CD / "DICOMDIR"], tmp_path / "out")
    assert not report.written and len(report.failed) == len(FRAGMENTS) + 1
    assert all("has no SOP Class UID" in line for line in report.failed[:-1])
    assert "is a DICOMDIR (the index of a CD): anonymize its folder" in report.failed[-1]


def test_files_without_file_meta_get_one_and_stay_readable(tmp_path):
    sources = [SAMPLES / "ExplVR_LitEndNoMeta.dcm", SAMPLES / "ExplVR_BigEndNoMeta.dcm",
               SAMPLES / "no_meta_group_length.dcm"]
    sources = [path for path in sources if read(path).get("SOPClassUID")]
    report = anonymized(sources, tmp_path / "out")
    assert len(report.written) == len(sources) >= 2 and not report.failed and not report.residues, report
    for path in report.written:
        meta = read(path).file_meta
        assert meta.TransferSyntaxUID and meta.MediaStorageSOPClassUID and meta.MediaStorageSOPInstanceUID
        assert meta.ImplementationClassUID == pydicom.uid.PYDICOM_IMPLEMENTATION_UID


# --------------------------------------------------------------------------- #
# One export: series, patients and references consistent
# --------------------------------------------------------------------------- #

def cd_images() -> list[Path]:
    return sorted(path for folder in CD_PATIENT_FOLDERS for path in (CD / folder).rglob("*") if path.is_file())


def test_a_cd_of_two_patients_stays_consistent(tmp_path):
    sources = cd_images()
    report = anonymized(sources, tmp_path / "out")
    assert len(report.written) == len(sources) == 31 and not report.failed and not report.residues, report
    assert report.patients == 2                                            # two folders hold one patient
    mapping: dict[str, str] = {}
    patients: dict[str, set[str]] = {}
    studies: dict[str, set[str]] = {}
    for number, path in numbered(report.written).items():
        source, copy = read(sources[number - 1]), read(path)
        assert_basic_profile(copy, path.name)
        check_uids(source, copy, mapping, path.name)
        patients.setdefault(f"{source.PatientID}|{source.PatientName}", set()).add((str(copy.PatientName), str(copy.PatientID)))
        studies.setdefault(str(source.StudyInstanceUID), set()).add(str(copy.StudyInstanceUID))
        assert copy.PixelData == source.PixelData
    assert all(len(names) == 1 for names in patients.values())            # one dummy per patient
    assert len({names.pop() for names in patients.values()}) == 2          # and a different one for each
    assert all(len(new) == 1 for new in studies.values())                  # a study keeps one UID
    assert len(set(mapping.values())) == len(mapping)                      # one-to-one


# --------------------------------------------------------------------------- #
# DICOMDIR: every encoding opened as a CD
# --------------------------------------------------------------------------- #

def burn_cd(variant: Path, folder: Path) -> Path:
    """A CD in `folder`: the three patients' folders and the variant written as its DICOMDIR."""
    folder.mkdir()
    for name in CD_PATIENT_FOLDERS:
        shutil.copytree(CD / name, folder / name)
    shutil.copy(variant, folder / "DICOMDIR")
    return folder / "DICOMDIR"


@pytest.mark.parametrize("variant", DICOMDIR_VARIANTS)
def test_every_dicomdir_encoding_opens_as_a_cd_and_is_anonymized(variant, tmp_path):
    dicomdir = burn_cd(CD / variant, tmp_path / "cd")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        collection = collect(dicomdir, MAX_BYTES, 10_000)
    sources = [image.path for series in collection.all_series() for image in series.images]
    assert collection.source == "dicomdir" and len(sources) == 31
    report = anonymize(sources, tmp_path / "out", MAX_BYTES, Options(), dicomdir=True)
    assert report.dicomdir is not None and len(report.written) == 31, report
    assert not report.failed and not report.residues, report
    reopened = collect(report.dicomdir, MAX_BYTES, 10_000)
    assert reopened.source == "dicomdir"
    assert sum(len(series.images) for series in reopened.all_series()) == 31
    names = {part for path in report.written for part in path.relative_to(tmp_path / "out").parts}
    assert not names & set(CD_PATIENT_FOLDERS)                             # the CD named its folders by patient ID


def test_the_tiny_alpha_cd_and_the_empty_dicomdir(tmp_path):
    collection = collect(CD / "TINY_ALPHA" / "DICOMDIR", MAX_BYTES, 10_000)
    sources = [image.path for series in collection.all_series() for image in series.images]
    assert len(sources) == 50
    report = anonymize(sources, tmp_path / "out", MAX_BYTES, Options(), dicomdir=True)
    assert len(report.written) == 50 and report.dicomdir and not report.residues and not report.failed, report
    empty = tmp_path / "empty"
    empty.mkdir()
    shutil.copy(CD / "DICOMDIR-empty.dcm", empty / "DICOMDIR")
    assert collect(empty / "DICOMDIR", MAX_BYTES, 10_000).all_series() == []


# --------------------------------------------------------------------------- #
# NIfTI / Analyze
# --------------------------------------------------------------------------- #

VOLUMES = sorted([*NIBABEL_DATA.glob("*.nii"), *NIBABEL_DATA.glob("*.nii.gz"), *NIBABEL_DATA.glob("*.hdr")])


def test_the_nifti_samples_are_there():
    names = {path.name for path in VOLUMES}
    assert {"anatomical.nii", "example4d.nii.gz", "example_nifti2.nii.gz", "standard.nii.gz", "analyze.hdr",
            "nifti1.hdr", "nifti2.hdr", "row_major.dconn.nii"} <= names


@pytest.mark.parametrize("path", VOLUMES, ids=lambda path: path.name)
def test_nifti_samples_are_read_with_nibabels_shape_and_affine(path):
    if path.suffix == ".hdr" and not path.with_suffix(".img").exists():
        with pytest.raises(MedImagingError, match="could not be read"):     # nibabel ships the header alone
            read_volume(path, MAX_BYTES, MAX_BYTES)
        return
    image = nibabel.load(str(path))
    if type(image).__name__.startswith("Cifti"):
        with pytest.raises(MedImagingError, match="CIFTI-2"):
            read_volume(path, MAX_BYTES, MAX_BYTES)
        return
    volume, lines = read_volume(path, MAX_BYTES, MAX_BYTES)
    shape = tuple(int(s) for s in image.shape)
    expected = shape + (1,) if len(shape) == 2 else shape
    assert volume.data.shape == expected and volume.stride == 1
    assert np.allclose(volume.affine, image.affine)
    assert lines[0].startswith("Format ")
    assert np.allclose(np.asarray(volume.data, dtype=float),
                       np.asarray(image.get_fdata() if len(shape) > 2 else image.get_fdata()[:, :, None]), equal_nan=True)


# --------------------------------------------------------------------------- #
# verify(): element by element
# --------------------------------------------------------------------------- #

def test_verify_finds_planted_identifiers_and_ignores_coincidences(tmp_path):
    """The element-wise check finds a name inside kept text, an original UID and the bytes of an unknown public
    element; a maker's name that starts like the institution's, and a dummy, are not residues."""
    from engine.formats.medical_imaging.anonymize import verify

    report = anonymized([SAMPLES / "CT_small.dcm"], tmp_path / "out")
    clean = report.written[0]
    assert verify([clean], {"Qwertyzx", "1.2.3.4.5.6", "TOSHIBA"}) == []
    planted = {
        "kept text": lambda ds: setattr(ds, "Manufacturer", "Qwertyzx's scanner"),
        "a UID": lambda ds: setattr(ds, "FrameOfReferenceUID", "1.2.3.4.5.6"),
        "unknown bytes": lambda ds: ds.add_new(0x00209999, "UN", b"xxQwertyzxxx"),
        "file meta": lambda ds: setattr(ds.file_meta, "ImplementationClassUID", "1.2.3.4.5.6"),
    }
    for number, (what, plant) in enumerate(planted.items()):
        copy = read(clean)
        plant(copy)
        target = tmp_path / f"planted{number}.dcm"
        copy.save_as(target)
        assert verify([target], {"Qwertyzx", "1.2.3.4.5.6"}), what
    copy = read(clean)
    copy.Manufacturer = "Radiology of Qwerty Zxcv Clinic, 2nd floor"      # an original of several words, inside
    copy.save_as(tmp_path / "phrase.dcm")
    assert verify([tmp_path / "phrase.dcm"], {"Qwerty Zxcv Clinic"})
    assert verify([tmp_path / "phrase.dcm"], {"Qwerty Zxcv Clinic"}, {copy.Manufacturer}) == []
    copy.Manufacturer = "Qwerty Zxcv Clinical Systems"                     # not the same words
    copy.save_as(tmp_path / "phrase.dcm")
    assert verify([tmp_path / "phrase.dcm"], {"Qwerty Zxcv Clinic"}) == []
    copy = read(clean)
    copy.Manufacturer = "TOSHIBA_MEC"
    copy.PatientName = "Anonymous^1"
    copy.save_as(tmp_path / "coincidence.dcm")
    assert verify([tmp_path / "coincidence.dcm"], {"TOSHIBA", "Anonymous"}, {"Anonymous^1"}) == []
