"""
Opening a medical image target for the tools: a volume file, a DICOM file (with the rest of its series in its
folder), a folder of DICOM files or a DICOMDIR. open_target() returns what the tools draw and describe:

  - a Volume (canonical RAS) for a NIfTI / NRRD / MetaImage / Analyze file, a DICOM series of parallel slices, an
    enhanced multi-frame volume;
  - frames (frames, rows, columns[, 3]) for a single 2-D image (X-ray, mammography...), a cine (ultrasound...) or
    a series that cannot be a volume, with the pixel size and the timing;
  - the description lines (identifiers hidden unless show_identifiers) and the notes (what was skipped, why
    pixels were not decoded).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from engine.formats.medical_imaging import MedImagingError
from engine.formats.medical_imaging.detect import is_dicomdir, is_volume_file


@dataclass
class Opened:
    kind: str                                         # volume | image | cine | metadata
    title: str
    lines: list[str] = field(default_factory=list)
    volume: object | None = None                      # canonical Volume
    frames: np.ndarray | None = None
    frame_indices: list[int] = field(default_factory=list)
    total_frames: int = 0
    pixel_mm: tuple[float, float] = (1.0, 1.0)
    modality: str = ""
    file_window: tuple[float, float] | None = None
    invert: bool = False
    frame_ms: float | None = None
    notes: list[str] = field(default_factory=list)


def _limits(settings):
    from engine.formats.medical_imaging.health import medimaging_settings
    from engine.formats.medical_imaging.volume import voxel_budget

    section = medimaging_settings(settings)
    return section, voxel_budget(section), int(section.max_file_mb) * 1024 * 1024


def open_target(path: Path, settings, series: str | int | None = None, show_identifiers: bool = False,
                pixels: bool = True) -> Opened:
    path = Path(path)
    section, budget, max_bytes = _limits(settings)
    if path.is_file() and is_volume_file(path):
        return _open_volume_file(path, budget, max_bytes)
    from engine.formats.medical_imaging.series import collect, describe_collection

    collection = collect(path, max_bytes, int(section.max_files), same_series_only=path.is_file() and not is_dicomdir(path))
    chosen = collection.pick(series)
    opened = Opened("metadata", chosen.label())
    if collection.source != "file" or len(collection.all_series()) > 1:
        opened.lines += describe_collection(collection)
        opened.lines.append(f"Shown: series {chosen.label()}")
    elif len(chosen.images) > 1:
        opened.lines.append(f"Series of {len(chosen.images)} files in this folder (same SeriesInstanceUID)")
    from engine.formats.medical_imaging.dicom import describe_dataset

    opened.lines += describe_dataset(chosen.first, show_identifiers)
    if not pixels:
        return opened
    _load_pixels(opened, chosen, budget, max_bytes, int(section.cine_max_frames))
    return opened


def _open_volume_file(path: Path, budget: int, max_bytes: int) -> Opened:
    from engine.formats.medical_imaging.volume import describe_geometry, describe_stats
    from engine.formats.medical_imaging.volumes import read_volume

    volume, header_lines = read_volume(path, budget, max_bytes)
    opened = Opened("volume", path.name, list(header_lines))
    opened.lines.append(describe_geometry(volume))
    canonical = volume.canonical()
    if volume.data.ndim == 4:
        opened.lines.append(f"4-D: {volume.data.shape[3]} volumes (time points / directions); the first is shown")
    opened.lines.append(describe_stats(canonical))
    opened.volume = canonical
    opened.notes += volume.notes
    return opened


def _evenly(count: int, limit: int) -> list[int]:
    if count <= limit:
        return list(range(count))
    return sorted({int(round(i * (count - 1) / (limit - 1))) for i in range(limit)})


def _load_pixels(opened: Opened, chosen, budget: int, max_bytes: int, cine_limit: int) -> None:
    from engine.formats.medical_imaging.dicom import (decode_frames, file_window, frame_count, frame_time_ms, is_cine, pixel_spacing,
                                         read_dataset, text)
    from engine.formats.medical_imaging.series import series_volume
    from engine.formats.medical_imaging.volume import describe_geometry, describe_stats

    first = chosen.first
    opened.modality = text(first, "Modality").upper()
    opened.file_window = file_window(first)
    opened.invert = text(first, "PhotometricInterpretation").upper() == "MONOCHROME1"
    if "Rows" not in first:
        opened.notes.append("no image in this file (a report, a presentation state or a DICOMDIR record)")
        return
    volume_like = len(chosen.images) > 1 or (frame_count(first) > 1 and not is_cine(first))
    if volume_like:
        try:
            volume = series_volume(chosen, budget, max_bytes)
            opened.kind, opened.volume = "volume", volume.canonical()
            opened.lines.append(describe_geometry(volume))
            opened.lines.append(describe_stats(opened.volume))
            opened.notes += volume.notes
            return
        except MedImagingError as exc:
            opened.notes.append(f"not assembled into a volume: {exc}")
    image = chosen.images[0]
    try:
        full = read_dataset(image.path, max_bytes, pixels=True)
        count = frame_count(full)
        indices = _evenly(count, max(2, cine_limit)) if count > 1 else [0]
        opened.frames = decode_frames(full, max_bytes, indices)
    except MedImagingError as exc:
        opened.notes.append(str(exc))
        return
    opened.frame_indices, opened.total_frames = indices, count
    opened.pixel_mm = pixel_spacing(full) or (1.0, 1.0)
    if count > 1 and is_cine(full):
        opened.kind = "cine"
        opened.frame_ms = frame_time_ms(full)
        if len(indices) < count:
            opened.notes.append(f"{len(indices)} of the {count} frames are used (medimaging.cine_max_frames)")
            if opened.frame_ms:
                opened.frame_ms *= (count - 1) / max(len(indices) - 1, 1)
    else:
        opened.kind = "image"
    frames = opened.frames
    if frames.ndim == 3:
        sample = frames.reshape(-1)[:: max(1, frames.size // 2_000_000)]
        units = " HU" if opened.modality == "CT" else ""
        opened.lines.append(f"Intensities{units}: min {float(sample.min()):.6g}, max {float(sample.max()):.6g}, "
                            f"mean {float(sample.mean()):.6g}")
