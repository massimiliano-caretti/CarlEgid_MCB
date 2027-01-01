"""
DICOM folders, DICOMDIR (a CD / DVD of exams) and series.

collect(): the DICOM files of a folder (recursively, bounded by medimaging.max_files), of a DICOMDIR (the files its
records reference, which must stay inside the DICOMDIR's folder: a record pointing outside is ignored), or the
series a single file belongs to (the other files of its folder with the same SeriesInstanceUID). Only the headers
are read (stop_before_pixels), grouped into studies and series.

A series becomes a volume (series_volume) when its images are parallel slices: sorted by the position of
ImagePositionPatient along the slice normal (the cross product of the ImageOrientationPatient row and column
directions), else by SliceLocation, else by InstanceNumber; the slice spacing is the median distance between
consecutive positions (irregular spacing and repeated positions - several echoes or time points - are reported, the
first image of each position kept). Images of a different size or orientation than the majority are left out (said).
The affine maps voxel (column, row, slice) to patient LPS millimetres (DICOM), converted to RAS for Volume.

An enhanced multi-frame file (one file, PerFrameFunctionalGroupsSequence with the plane positions) is a volume too;
a cine (ultrasound...) is not: its frames are time (engine/formats/medical_imaging/render.py writes it as GIF / MP4).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from engine.formats.health.privacy import dicom_year
from engine.formats.medical_imaging import MedImagingError
from engine.formats.medical_imaging.detect import has_dicom_magic, is_dicomdir
from engine.formats.medical_imaging.dicom import (decode_frames, file_window, frame_count, is_cine, number,
                                     orientation, pixel_spacing, position, read_dataset, text)
from engine.formats.medical_imaging.volume import LPS_TO_RAS, Volume, stride_for

MAX_DEPTH = 8


@dataclass
class Image:
    path: Path
    ds: object                          # the header (pydicom Dataset without pixels)


@dataclass
class Series:
    uid: str
    images: list[Image] = field(default_factory=list)

    @property
    def first(self):
        return self.images[0].ds

    def label(self) -> str:
        ds = self.first
        number_text = text(ds, "SeriesNumber")
        description = text(ds, "SeriesDescription") or text(ds, "ProtocolName")
        return " ".join(p for p in (f"#{number_text}" if number_text else "", text(ds, "Modality"),
                                    f"'{description}'" if description else "") if p) or "series"

    def summary(self) -> str:
        ds = self.first
        frames = sum(frame_count(i.ds) for i in self.images)
        size = f"{text(ds, 'Columns')} x {text(ds, 'Rows')}" if "Rows" in ds else "no pixels"
        kind = "cine" if len(self.images) == 1 and is_cine(ds) else ""
        return (f"{self.label()}: {len(self.images)} files" + (f", {frames} frames" if frames != len(self.images) else "")
                + f", {size}" + (f", {kind}" if kind else ""))


@dataclass
class Study:
    uid: str
    series: list[Series] = field(default_factory=list)

    def label(self) -> str:
        ds = self.series[0].first
        # The study date with its year only: the day of an exam identifies the patient
        parts = [text(ds, "StudyDescription"), dicom_year(text(ds, "StudyDate")), text(ds, "Modality")]
        return ", ".join(p for p in parts if p) or "study"


@dataclass
class Collection:
    root: Path
    studies: list[Study] = field(default_factory=list)
    skipped: int = 0                    # files not DICOM / not readable
    truncated: bool = False             # more files than medimaging.max_files
    source: str = "folder"              # folder | dicomdir | file

    def all_series(self) -> list[Series]:
        return [s for study in self.studies for s in study.series]

    def pick(self, choice: str | int | None) -> Series:
        """A series by its number in the listing (1-based), its SeriesNumber, or the largest one."""
        series = self.all_series()
        if not series:
            raise MedImagingError("no DICOM image found")
        if choice in (None, ""):
            return max(series, key=lambda s: sum(frame_count(i.ds) for i in s.images))
        value = str(choice).strip().lstrip("#")
        if value.isdigit() and 1 <= int(value) <= len(series):
            return series[int(value) - 1]
        for candidate in series:
            if text(candidate.first, "SeriesNumber") == value or candidate.uid == value:
                return candidate
        raise MedImagingError(f"series {choice!r} not found (1-{len(series)} in the listing)")


def _is_candidate(path: Path) -> bool:
    return path.suffix.lower() in (".dcm", ".dicom", ".ima", "") or has_dicom_magic(path)


def _walk(folder: Path, limit: int) -> tuple[list[Path], bool]:
    found: list[Path] = []
    base_depth = len(folder.parts)
    for root, dirs, files in os.walk(folder, followlinks=False):
        if len(Path(root).parts) - base_depth >= MAX_DEPTH:
            dirs[:] = []
        dirs.sort()
        for name in sorted(files):
            path = Path(root) / name
            if path.is_symlink() or name.upper() == "DICOMDIR":
                continue
            if _is_candidate(path):
                found.append(path)
                if len(found) >= limit:
                    return found, True
    return found, False


def dicomdir_files(path: Path, max_bytes: int, limit: int) -> tuple[list[Path], bool]:
    """The files referenced by a DICOMDIR, inside its folder only."""
    from pydicom.fileset import FileSet

    ds = read_dataset(path, max_bytes)
    root = path.parent.resolve()
    files: list[Path] = []
    try:
        instances = list(FileSet(ds))
        candidates = [Path(instance.path) for instance in instances]
    except Exception:                           # a non-standard DICOMDIR: its ReferencedFileID values
        candidates = []
        for record in ds.get("DirectoryRecordSequence") or []:
            parts = record.get("ReferencedFileID")
            if parts:
                parts = [parts] if isinstance(parts, str) else list(parts)
                candidates.append(root.joinpath(*[str(p) for p in parts]))
    for candidate in candidates:
        real = Path(os.path.realpath(candidate))
        if real != root and root not in real.parents:
            continue                            # a record pointing outside the CD: ignored
        if real.is_file():
            files.append(real)
        if len(files) >= limit:
            return files, True
    return files, False


def collect(path: Path, max_bytes: int, max_files: int, same_series_only: bool = False) -> Collection:
    """Studies and series of a folder, a DICOMDIR or one file (with the rest of its series in its folder)."""
    path = Path(path)
    if path.is_dir():
        dicomdir = next((p for p in path.iterdir() if p.name.upper() == "DICOMDIR" and p.is_file()), None)
        if dicomdir is not None:
            return collect(dicomdir, max_bytes, max_files)
        files, truncated = _walk(path, max_files)
        collection = Collection(path, source="folder", truncated=truncated)
    elif is_dicomdir(path):
        files, truncated = dicomdir_files(path, max_bytes, max_files)
        collection = Collection(path.parent, source="dicomdir", truncated=truncated)
    else:
        first = read_dataset(path, max_bytes)
        uid = text(first, "SeriesInstanceUID")
        files = [path]
        truncated = False
        if same_series_only and uid and not is_cine(first):
            siblings, truncated = _walk_flat(path.parent, max_files)
            files = [path] + [p for p in siblings if p != path]
        collection = Collection(path.parent, source="file", truncated=truncated)
        if same_series_only and uid:
            collection.studies = _group(files, max_bytes, collection, only_series=uid)
            return collection
    collection.studies = _group(files, max_bytes, collection)
    return collection


def _walk_flat(folder: Path, limit: int) -> tuple[list[Path], bool]:
    found = []
    for path in sorted(folder.iterdir()):
        if path.is_file() and not path.is_symlink() and path.name.upper() != "DICOMDIR" and _is_candidate(path):
            found.append(path)
            if len(found) >= limit:
                return found, True
    return found, False


def _group(files: list[Path], max_bytes: int, collection: Collection, only_series: str | None = None) -> list[Study]:
    studies: dict[str, Study] = {}
    series_by_uid: dict[str, Series] = {}
    for path in files:
        try:
            ds = read_dataset(path, max_bytes)
        except MedImagingError:
            collection.skipped += 1
            continue
        if "DirectoryRecordSequence" in ds:
            continue
        series_uid = text(ds, "SeriesInstanceUID") or f"no-uid:{path.parent}"
        if only_series and series_uid != only_series:
            continue
        study_uid = text(ds, "StudyInstanceUID") or "no-study"
        study = studies.setdefault(study_uid, Study(study_uid))
        if series_uid not in series_by_uid:
            series_by_uid[series_uid] = Series(series_uid)
            study.series.append(series_by_uid[series_uid])
        series_by_uid[series_uid].images.append(Image(path, ds))
    for study in studies.values():
        study.series.sort(key=lambda s: (number(s.first, "SeriesNumber", 1e9), s.uid))
    return list(studies.values())


def describe_collection(collection: Collection) -> list[str]:
    lines = []
    count = sum(len(s.images) for s in collection.all_series())
    origin = {"dicomdir": "DICOMDIR", "folder": "folder", "file": "file"}[collection.source]
    lines.append(f"{origin}: {count} DICOM files, {len(collection.studies)} studies, {len(collection.all_series())} series"
                 + (f" ({collection.skipped} other files skipped)" if collection.skipped else "")
                 + (" - more files than medimaging.max_files: the rest was not read" if collection.truncated else ""))
    number_in_list = 0
    for study in collection.studies:
        lines.append(f"Study: {study.label()}")
        for series in study.series:
            number_in_list += 1
            lines.append(f"  {number_in_list}. {series.summary()}")
    return lines


# --------------------------------------------------------------------------- #
# Volumes
# --------------------------------------------------------------------------- #

def _majority(images: list[Image]) -> tuple[list[Image], int]:
    keys = [(text(i.ds, "Rows"), text(i.ds, "Columns"), tuple(round(v, 3) for v in orientation(i.ds))) for i in images]
    best = max(set(keys), key=keys.count)
    kept = [image for image, key in zip(images, keys) if key == best]
    return kept, len(images) - len(kept)


def sort_slices(images: list[Image]) -> tuple[list[Image], list[float], list[str]]:
    """(images in slice order, their positions along the normal in mm, notes)."""
    notes: list[str] = []
    images, dropped = _majority(images)
    if dropped:
        notes.append(f"{dropped} images of another size or orientation left out of the volume")
    iop = orientation(images[0].ds)
    if len(iop) == 6 and all(len(position(i.ds)) == 3 for i in images):
        normal = np.cross(np.array(iop[:3]), np.array(iop[3:]))
        keyed = [(float(np.dot(normal, position(i.ds))), i) for i in images]
        how = "ImagePositionPatient"
    elif all(number(i.ds, "SliceLocation") is not None for i in images):
        keyed = [(float(number(i.ds, "SliceLocation")), i) for i in images]
        how = "SliceLocation"
    else:
        keyed = [(float(number(i.ds, "InstanceNumber", n)), i) for n, i in enumerate(images)]
        how = "InstanceNumber (no positions in the files)"
    keyed.sort(key=lambda item: (item[0], number(item[1].ds, "InstanceNumber", 0)))
    unique: list[tuple[float, Image]] = []
    for value, image in keyed:
        if unique and abs(value - unique[-1][0]) < 1e-4:
            continue
        unique.append((value, image))
    if len(unique) < len(keyed):
        notes.append(f"{len(keyed) - len(unique)} images repeat a position (several echoes / time points?): the "
                     "first image of each position is used")
    notes.append(f"slices sorted by {how}")
    if how.startswith("InstanceNumber"):
        # instance numbers are not millimetres: the slices are spaced by the declared spacing (review 2026-10-29)
        first = unique[0][1].ds
        declared = [(n, number(first, n)) for n in ("SpacingBetweenSlices", "SliceThickness")]
        source, step = next(((n, v) for n, v in declared if v and v > 0), ("", 1.0))
        notes.append(f"slice spacing {step:.3g} mm from {source}" if source else
                     "slice spacing unknown (no SpacingBetweenSlices / SliceThickness): 1 mm assumed")
        return [i for _, i in unique], [k * float(step) for k in range(len(unique))], notes
    return [i for _, i in unique], [v for v, _ in unique], notes


def series_volume(series: Series, voxel_budget: int, max_bytes: int) -> Volume:
    """The series as a Volume (RAS affine), read with a stride when it exceeds the voxel budget."""
    images = series.images
    if len(images) == 1 and frame_count(images[0].ds) > 1 and not is_cine(images[0].ds):
        return _multiframe_volume(images[0], voxel_budget, max_bytes)
    if len(images) == 1 or is_cine(images[0].ds):
        raise MedImagingError("a single image or a cine, not a volume")
    ordered, positions, notes = sort_slices(images)
    if len(ordered) < 2:
        raise MedImagingError("fewer than two distinct slices: not a volume")
    first = ordered[0].ds
    rows, columns = int(first.Rows), int(first.Columns)
    stride = stride_for((columns, rows, len(ordered)), voxel_budget)
    chosen = ordered[::stride]
    slices = []
    for image in chosen:
        full = read_dataset(image.path, max_bytes, pixels=True)
        frames = decode_frames(full, max_bytes)
        if frames.ndim != 3:
            raise MedImagingError("colour images are not assembled into a volume")
        slices.append(frames[0][::stride, ::stride])
    data = np.stack(slices, axis=-1).transpose(1, 0, 2)          # (column i, row j, slice k)
    steps = np.diff(positions)
    spacing_k = float(np.median(steps)) * stride if len(steps) else (number(first, "SliceThickness", 1.0) or 1.0)
    if len(steps) and (steps.max() - steps.min()) > max(0.01, 0.1 * abs(float(np.median(steps)))):
        notes.append(f"irregular slice spacing ({steps.min():.3g} .. {steps.max():.3g} mm): the median "
                     f"{np.median(steps):.3g} mm is used")
    affine = _affine(first, ordered, stride, spacing_k)
    volume = Volume(data, affine, text(first, "Modality").upper(), "HU" if text(first, "Modality").upper() == "CT" else "",
                    file_window(first), text(first, "PhotometricInterpretation").upper(), stride, notes)
    return volume


def _affine(first, ordered: list[Image], stride: int, spacing_k: float) -> np.ndarray:
    iop = orientation(first)
    row_dir, col_dir = (np.array(iop[:3]), np.array(iop[3:])) if len(iop) == 6 else (np.array([1.0, 0, 0]), np.array([0, 1.0, 0]))
    spacing = pixel_spacing(first) or (1.0, 1.0)
    origin = np.array(position(first) or [0.0, 0.0, 0.0])
    last = position(ordered[-1].ds)
    if len(last) == 3 and len(ordered) > 1 and len(position(first)) == 3:
        slice_dir = (np.array(last) - origin) / (len(ordered) - 1) * stride
    else:
        slice_dir = np.cross(row_dir, col_dir) * spacing_k
    lps = np.eye(4)
    lps[:3, 0] = row_dir * spacing[1] * stride          # i = column index: along the row direction, column spacing
    lps[:3, 1] = col_dir * spacing[0] * stride          # j = row index: along the column direction, row spacing
    lps[:3, 2] = slice_dir if np.linalg.norm(slice_dir) > 0 else np.cross(row_dir, col_dir)
    lps[:3, 3] = origin
    return LPS_TO_RAS @ lps


def _multiframe_volume(image: Image, voxel_budget: int, max_bytes: int) -> Volume:
    ds = read_dataset(image.path, max_bytes, pixels=True)
    count = frame_count(ds)
    stride = stride_for((int(ds.Columns), int(ds.Rows), count), voxel_budget)
    indices = list(range(0, count, stride))
    frames = decode_frames(ds, max_bytes, indices)
    if frames.ndim != 3:
        raise MedImagingError("colour frames are not assembled into a volume")
    positions = [position(ds, i) for i in indices]
    notes = ["frames of one enhanced multi-frame file"]
    iop = orientation(ds)
    if len(iop) == 6 and all(len(p) == 3 for p in positions):
        normal = np.cross(np.array(iop[:3]), np.array(iop[3:]))
        order = np.argsort([float(np.dot(normal, p)) for p in positions])
        frames = frames[order]
        positions = [positions[i] for i in order]
    data = frames[:, ::stride, ::stride].transpose(2, 1, 0)
    row_dir, col_dir = (np.array(iop[:3]), np.array(iop[3:])) if len(iop) == 6 else (np.array([1.0, 0, 0]), np.array([0, 1.0, 0]))
    spacing = pixel_spacing(ds) or (1.0, 1.0)
    lps = np.eye(4)
    lps[:3, 0] = row_dir * spacing[1] * stride
    lps[:3, 1] = col_dir * spacing[0] * stride
    if all(len(p) == 3 for p in positions) and len(positions) > 1:
        lps[:3, 2] = (np.array(positions[-1]) - np.array(positions[0])) / (len(positions) - 1)
        lps[:3, 3] = positions[0]
    else:
        thickness = number(ds, "SpacingBetweenSlices") or number(ds, "SliceThickness") or 1.0
        lps[:3, 2] = np.cross(row_dir, col_dir) * thickness * stride
    modality = text(ds, "Modality").upper()
    return Volume(data, LPS_TO_RAS @ lps, modality, "HU" if modality == "CT" else "", file_window(ds),
                  text(ds, "PhotometricInterpretation").upper(), stride, notes)


__all__ = ["Collection", "Series", "Study", "collect", "describe_collection", "series_volume",
           "sort_slices"]
