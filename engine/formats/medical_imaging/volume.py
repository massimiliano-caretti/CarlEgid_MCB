"""
A volume of voxels in one shape for every format (DICOM series, NIfTI, Analyze, NRRD, MetaImage).

  data     array indexed (i, j, k) like nibabel (i the fastest axis of the file), in physical units after the
           rescale (Hounsfield units for CT), float32 or the file's integer type
  affine   4x4 voxel (i, j, k, 1) -> RAS+ millimetres (+x right, +y anterior, +z superior); a DICOM / MetaImage /
           NRRD-in-LPS position is converted (x and y negated)
  canonical()  the data reoriented to the closest RAS axes (whole-axis flips and swaps only, never resampled): then
           axial = a z plane, coronal = a y plane, sagittal = an x plane
  plane()  a slice as a 2-D array in the radiological display convention (the patient's right on the left of the
           image, anterior / superior at the top) with the millimetres of its rows and columns, so the preview keeps
           the true proportions

Intensity statistics (stats) are computed on a bounded sample of the voxels.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

PLANES = ("axial", "coronal", "sagittal")
STATS_SAMPLE = 4_000_000                 # voxels sampled for the statistics
LPS_TO_RAS = np.diag([-1.0, -1.0, 1.0, 1.0])


@dataclass
class Volume:
    data: np.ndarray
    affine: np.ndarray
    modality: str = ""
    units: str = ""
    window: tuple[float, float] | None = None        # (center, width) given by the file
    photometric: str = "MONOCHROME2"
    stride: int = 1                                  # >1 = read with a stride (too large for the memory budget)
    notes: list[str] = field(default_factory=list)

    @property
    def spacing(self) -> tuple[float, float, float]:
        return tuple(float(v) for v in np.sqrt((self.affine[:3, :3] ** 2).sum(axis=0)))

    def orientation(self) -> str:
        """Axis codes of the voxel axes (e.g. "RAS", "LPS")."""
        from nibabel.orientations import aff2axcodes

        try:
            return "".join(aff2axcodes(self.affine))
        except Exception:
            return "unknown"

    def canonical(self) -> "Volume":
        """The data with its first three axes along R, A, S (flips / transpositions only)."""
        from nibabel.orientations import apply_orientation, inv_ornt_aff, io_orientation

        ornt = io_orientation(self.affine)
        if np.array_equal(ornt, [[0, 1], [1, 1], [2, 1]]):
            return self
        data = apply_orientation(self.data, ornt)
        affine = self.affine @ inv_ornt_aff(ornt, self.data.shape[:3])
        return Volume(np.ascontiguousarray(data), affine, self.modality, self.units, self.window, self.photometric,
                      self.stride, list(self.notes))

    def plane_count(self, plane: str) -> int:
        axis = {"sagittal": 0, "coronal": 1, "axial": 2}[plane]
        return int(self.data.shape[axis])

    def plane(self, plane: str, index: int | None = None, time: int = 0) -> tuple[np.ndarray, float, float]:
        """
        (2-D slice for display, mm per row, mm per column). Call on a canonical() volume. index None = the middle;
        a 4-D volume shows the time point `time`.
        """
        data = self.data if self.data.ndim == 3 else self.data[..., min(max(time, 0), self.data.shape[3] - 1)]
        count = self.plane_count(plane)
        index = count // 2 if index is None else min(max(int(index), 0), count - 1)
        dx, dy, dz = self.spacing
        if plane == "axial":           # rows: anterior at the top; columns: the patient's right on the left
            image, row_mm, col_mm = data[:, :, index].T[::-1, ::-1], dy, dx
        elif plane == "coronal":       # rows: superior at the top; columns: right on the left
            image, row_mm, col_mm = data[:, index, :].T[::-1, ::-1], dz, dx
        else:                          # sagittal, seen from the patient's left: anterior on the left, superior at the top
            image, row_mm, col_mm = data[index, :, :].T[::-1, ::-1], dz, dy
        return np.ascontiguousarray(image), row_mm, col_mm

    def stats(self) -> dict:
        flat = np.ravel(self.data, order="K")      # a view in memory order (a transposed volume is not copied)
        if flat.size > STATS_SAMPLE:
            flat = flat[:: flat.size // STATS_SAMPLE + 1]
        flat = flat[np.isfinite(flat)] if np.issubdtype(flat.dtype, np.floating) else flat
        if flat.size == 0:
            return {"min": 0.0, "max": 0.0, "mean": 0.0, "std": 0.0, "p1": 0.0, "p99": 0.0}
        low, high = np.percentile(flat, [1, 99])
        return {"min": float(flat.min()), "max": float(flat.max()), "mean": float(flat.mean()),
                "std": float(flat.std()), "p1": float(low), "p99": float(high)}


def describe_geometry(volume: Volume) -> str:
    shape = " x ".join(str(s) for s in volume.data.shape)
    spacing = " x ".join(f"{v:.3g}" for v in volume.spacing)
    text = f"Volume {shape} voxels, voxel size {spacing} mm, orientation {volume.orientation()}"
    if volume.stride > 1:
        text += f" (read every {volume.stride} voxels: too large for the memory budget)"
    return text


def describe_stats(volume: Volume) -> str:
    stats = volume.stats()
    units = f" {volume.units}" if volume.units else ""
    return (f"Intensities{units}: min {stats['min']:.6g}, max {stats['max']:.6g}, mean {stats['mean']:.6g}, "
            f"std {stats['std']:.6g}, 1st-99th percentile {stats['p1']:.6g} .. {stats['p99']:.6g}")


def voxel_budget(settings) -> int:
    """Voxels a volume may hold in memory: medimaging.max_voxels, or 0 = 1/16 of the free memory in float32."""
    configured = int(getattr(settings, "max_voxels", 0) or 0)
    if configured > 0:
        return configured
    try:
        import psutil

        free = int(psutil.virtual_memory().available)
    except Exception:
        free = 4 * 1024 ** 3
    return int(min(512_000_000, max(16_000_000, free // 16 // 4)))


def stride_for(shape: tuple[int, ...], budget: int) -> int:
    """The smallest stride (same on every spatial axis) that brings the voxel count under the budget."""
    count = int(np.prod([int(s) for s in shape], dtype=np.int64))
    stride = 1
    while count > budget and stride < 64:
        stride += 1
        count = int(np.prod([-(-int(s) // stride) for s in shape[:3]] + [int(s) for s in shape[3:]], dtype=np.int64))
    return stride
