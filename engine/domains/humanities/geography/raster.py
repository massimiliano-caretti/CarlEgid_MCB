"""
Rasters without GDAL: digital elevation models and single-band imagery read with numpy (+ Pillow for TIFF), and the
terrain / imagery computations of the Geography agent.

Readers
  ESRI ASCII grid (.asc)   header ncols / nrows / xllcorner|xllcenter / yllcorner|yllcenter / cellsize / NODATA
  SRTM .hgt                1201 x 1201 (3") or 3601 x 3601 (1") big-endian int16, the tile from its name (N44E010)
  GeoTIFF (.tif / .tiff)   single-band int / float images Pillow opens (uncompressed, LZW, Deflate...); the
                           georeference from ModelPixelScale + ModelTiepoint, the model type and EPSG from the GeoKey
                           directory, NoData from GDAL_NODATA. Tiled / exotic files need rasterio (optional).
Computations (cell sizes in metres: per row for geographic grids, so slopes are right at every latitude)
  stats, point value (bilinear), elevation profile (with gain / loss), slope and aspect (Horn 1981), hillshade
  (ESRI's formula), hydrology (priority-flood depression filling with epsilon, Barnes et al. 2014; D8 steepest
  descent; flow accumulation; the watershed upstream of an outlet; streams above an accumulation threshold), NDVI.
Large grids are decimated to the configured cell budget (geography.max_raster_cells / max_hydrology_cells) and the
result says so.
"""

from __future__ import annotations

import heapq
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from engine.domains.humanities.geography import GeographyError

RASTER_SUFFIXES = (".asc", ".hgt", ".tif", ".tiff")
NODATA_TAG, SCALE_TAG, TIEPOINT_TAG, GEOKEYS_TAG = 42113, 33550, 33922, 34735
TRANSFORM_TAG = 34264                     # ModelTransformationTag: a 4 x 4 affine matrix instead of scale + tie point
SLOPE_CLASSES = (0, 5, 15, 30, 45, 90)
ASPECTS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


@dataclass
class Raster:
    values: np.ndarray                    # float64 rows north -> south, NaN = no data
    x0: float                             # west edge of the first column
    y0: float                             # north edge of the first row
    dx: float                             # cell width (degrees when geographic, else map units)
    dy: float                             # cell height (positive)
    geographic: bool = True
    crs: str = ""                         # "EPSG:4326", "EPSG:32632"... when known
    notes: list[str] = field(default_factory=list)

    @property
    def shape(self) -> tuple[int, int]:
        return self.values.shape

    def bounds(self) -> dict:
        rows, cols = self.shape
        return {"west": self.x0, "east": self.x0 + cols * self.dx, "south": self.y0 - rows * self.dy,
                "north": self.y0}

    def row_y(self) -> np.ndarray:
        return self.y0 - (np.arange(self.shape[0]) + 0.5) * self.dy

    def cell_metres(self) -> tuple[np.ndarray, float]:
        """(dx in metres per row, dy in metres) — geographic grids use the ellipsoid's degree lengths per latitude."""
        if not self.geographic:
            return np.full(self.shape[0], float(self.dx)), float(self.dy)
        phi = np.radians(self.row_y())
        per_lon = 111412.84 * np.cos(phi) - 93.5 * np.cos(3 * phi)
        centre = math.radians(float(np.mean(self.row_y())))
        per_lat = 111132.92 - 559.82 * math.cos(2 * centre) + 1.175 * math.cos(4 * centre)
        return np.maximum(per_lon * self.dx, 1e-6), per_lat * self.dy


# --------------------------------------------------------------------------- #
# Readers
# --------------------------------------------------------------------------- #

def read_raster(path: Path, max_cells: int = 30_000_000) -> Raster:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".asc":
        raster = _read_asc(path)
    elif suffix == ".hgt":
        raster = _read_hgt(path)
    elif suffix in (".tif", ".tiff"):
        raster = _read_tiff(path)
    else:
        raster = _read_plain_image(path)
    return decimate(raster, max_cells)


def decimate(raster: Raster, max_cells: int) -> Raster:
    rows, cols = raster.shape
    if rows * cols <= max_cells:
        return raster
    step = int(math.ceil(math.sqrt(rows * cols / max_cells)))
    raster.values = raster.values[::step, ::step]
    # every kept value was measured at the CENTRE of its original cell: the coarser grid is shifted so that its cell
    # centres stay on those points (else every value would move by (step - 1) / 2 original cells to the south-east)
    raster.x0 -= (step - 1) * raster.dx / 2
    raster.y0 += (step - 1) * raster.dy / 2
    raster.dx, raster.dy = raster.dx * step, raster.dy * step
    raster.notes.append(f"grid of {rows} x {cols} cells decimated by {step} (every {step}th cell) to stay within "
                        f"{max_cells:,} cells: the resolution is {step} times coarser")
    return raster


def _read_asc(path: Path) -> Raster:
    header: dict[str, float] = {}
    skip = 0
    with open(path, encoding="ascii", errors="replace") as handle:
        for line in handle:
            parts = line.split()
            if len(parts) == 2 and re.match(r"^[a-zA-Z_]+$", parts[0]):
                header[parts[0].lower()] = float(parts[1])
                skip += 1
            else:
                break
    try:
        cols, rows = int(header["ncols"]), int(header["nrows"])
        dx = header.get("cellsize", header.get("dx"))
        dy = header.get("cellsize", header.get("dy"))
        if "xllcorner" in header:
            x0 = header["xllcorner"]
        else:
            x0 = header["xllcenter"] - dx / 2
        if "yllcorner" in header:
            south = header["yllcorner"]
        else:
            south = header["yllcenter"] - dy / 2
    except (KeyError, TypeError) as exc:
        raise GeographyError(f"{path.name}: not an ESRI ASCII grid (header ncols / nrows / xllcorner / yllcorner / "
                             "cellsize)") from exc
    values = np.loadtxt(path, skiprows=skip, dtype=np.float64, ndmin=2)
    if values.shape != (rows, cols):
        raise GeographyError(f"{path.name}: {values.shape[0]} x {values.shape[1]} values, header says {rows} x {cols}")
    if "nodata_value" in header:
        values[values == header["nodata_value"]] = np.nan
    y0 = south + rows * dy
    geographic = -180.5 <= x0 <= 360 and -90.5 <= south and y0 <= 90.5 and dx < 1
    raster = Raster(values, x0, y0, dx, dy, geographic, "EPSG:4326 (assumed)" if geographic else "")
    raster.notes.append("ESRI ASCII grids carry no coordinate system: "
                        + ("degrees assumed from the coordinate ranges" if geographic else
                           "projected map units (metres) assumed"))
    return raster


def _read_hgt(path: Path) -> Raster:
    match = re.match(r"^([NS])(\d{1,2})([EW])(\d{1,3})", path.name.upper())
    if not match:
        raise GeographyError(f"{path.name}: SRTM tiles are named like N44E010.hgt (the south-west corner)")
    size = path.stat().st_size
    side = int(round(math.sqrt(size / 2)))
    if side * side * 2 != size or side not in (1201, 3601):
        raise GeographyError(f"{path.name}: {size} bytes is not a 1201² or 3601² SRTM tile")
    lat = int(match.group(2)) * (1 if match.group(1) == "N" else -1)
    lon = int(match.group(4)) * (1 if match.group(3) == "E" else -1)
    values = np.fromfile(path, dtype=">i2").reshape(side, side).astype(np.float64)
    values[values == -32768] = np.nan
    cell = 1.0 / (side - 1)
    return Raster(values, lon - cell / 2, lat + 1 + cell / 2, cell, cell, True, "EPSG:4326 (WGS84, EGM96 heights)",
                  [f"SRTM tile {path.stem} ({'1' if side == 3601 else '3'} arc-second)"])


def _geokeys(tags) -> dict[int, int]:
    directory = tags.get(GEOKEYS_TAG)
    if not directory or len(directory) < 4:
        return {}
    keys = {}
    for i in range(4, min(len(directory), 4 + 4 * int(directory[3])), 4):
        key, location, _count, value = directory[i:i + 4]
        if location == 0:
            keys[int(key)] = int(value)
    return keys


def _read_tiff(path: Path) -> Raster:
    from PIL import Image

    # Pillow's own decompression-bomb limit stays on (it is process-wide: never switched off here); a grid larger
    # than it is refused with the rasterio hint below
    try:
        with Image.open(path) as image:
            tags = dict(image.tag_v2) if hasattr(image, "tag_v2") else {}
            if image.mode not in ("F", "I", "I;16", "I;16S", "I;16B", "L"):
                raise GeographyError(f"{path.name}: {image.mode} TIFF (several bands or a palette): give one band "
                                     "per file or install rasterio")
            values = np.asarray(image, dtype=np.float64).copy()
    except GeographyError:
        raise
    except Image.DecompressionBombError as exc:
        raise GeographyError(f"{path.name}: the grid is too large to read safely with Pillow ({exc}); rasterio / "
                             "GDAL read large GeoTIFFs window by window") from exc
    except Exception as exc:
        raise GeographyError(f"{path.name}: Pillow cannot read this TIFF ({exc}); rasterio / GDAL read every "
                             "GeoTIFF") from exc
    nodata = tags.get(NODATA_TAG)
    if nodata not in (None, ""):
        try:
            values[values == float(str(nodata).strip().strip("\x00"))] = np.nan
        except ValueError:
            pass
    keys = _geokeys(tags)
    scale, tie = tags.get(SCALE_TAG), tags.get(TIEPOINT_TAG)
    notes: list[str] = []
    matrix = tags.get(TRANSFORM_TAG)
    if scale and tie and len(tie) >= 6:
        dx, dy = float(scale[0]), float(scale[1])
        x0, y0 = float(tie[3]) - float(tie[0]) * dx, float(tie[4]) + float(tie[1]) * dy
        if keys.get(1025) == 2:                     # PixelIsPoint: the tie point is a cell centre
            x0, y0 = x0 - dx / 2, y0 + dy / 2
    elif matrix and len(matrix) >= 8 and not float(matrix[1]) and not float(matrix[4]):
        # x = a col + d, y = f row + h (no rotation): f < 0 is the usual north-up grid
        dx, f, x0, y0 = float(matrix[0]), float(matrix[5]), float(matrix[3]), float(matrix[7])
        if f > 0:                                   # rows run south -> north: stored north first like every grid
            values, y0 = values[::-1].copy(), y0 + values.shape[0] * f
        dy = abs(f)
        if keys.get(1025) == 2:
            x0, y0 = x0 - dx / 2, y0 + dy / 2
        notes.append("georeference read from the ModelTransformationTag (34264)")
        scale = (dx, dy)
    else:
        if matrix:
            notes.append("the ModelTransformationTag (34264) rotates or shears the grid: not supported here, warp it "
                         "north-up with GDAL / rasterio first")
        rows, cols = values.shape
        x0, y0, dx, dy = 0.0, float(rows), 1.0, 1.0
        notes.append("no georeference in the TIFF: pixel coordinates only")
    model = keys.get(1024)
    geographic = model == 2 or (model is None and bool(scale) and -180.5 <= x0 <= 360 and abs(y0) <= 90.5 and dx < 1)
    epsg = keys.get(3072) or keys.get(2048)
    crs = f"EPSG:{epsg}" if epsg and epsg != 32767 else ("EPSG:4326 (assumed)" if geographic else "")
    return Raster(values, x0, y0, dx, abs(dy), geographic, crs, notes)


def _read_plain_image(path: Path) -> Raster:
    """A band in another image format (Sentinel-2 .jp2 when Pillow has OpenJPEG): values only, no georeference."""
    from PIL import Image

    try:
        with Image.open(path) as image:
            values = np.asarray(image if image.mode in ("F", "I", "I;16", "L") else image.convert("L"),
                                dtype=np.float64).copy()
    except Exception as exc:
        raise GeographyError(f"{path.name}: not readable as a raster ({exc}); rasterio reads every format") from exc
    rows, _ = values.shape
    return Raster(values, 0.0, float(rows), 1.0, 1.0, False, "", ["no georeference read: pixel coordinates"])


# --------------------------------------------------------------------------- #
# Computations
# --------------------------------------------------------------------------- #

def stats(raster: Raster) -> dict:
    valid = raster.values[np.isfinite(raster.values)]
    rows, cols = raster.shape
    dxm, dym = raster.cell_metres()
    result = {"rows": rows, "columns": cols, "bounds": {k: round(v, 6) for k, v in raster.bounds().items()},
              "cell_size": {"x": raster.dx, "y": raster.dy, "units": "degrees" if raster.geographic else "map units",
                            "x_m_centre": round(float(dxm[rows // 2]), 2), "y_m": round(dym, 2)},
              "crs": raster.crs or "unknown", "no_data_cells": int(rows * cols - valid.size)}
    if valid.size:
        result.update(min=round(float(valid.min()), 3), max=round(float(valid.max()), 3),
                      mean=round(float(valid.mean()), 3), median=round(float(np.median(valid)), 3),
                      std=round(float(valid.std()), 3))
    return result


def value_at(raster: Raster, x: float, y: float) -> float | None:
    """Bilinear value at (x = lon, y = lat) or map coordinates; None outside the grid or on no-data cells."""
    col = (float(x) - raster.x0) / raster.dx - 0.5
    row = (raster.y0 - float(y)) / raster.dy - 0.5
    rows, cols = raster.shape
    if not (-0.5 <= col <= cols - 0.5 and -0.5 <= row <= rows - 0.5):
        return None
    c0, r0 = int(min(max(math.floor(col), 0), cols - 1)), int(min(max(math.floor(row), 0), rows - 1))
    c1, r1 = min(c0 + 1, cols - 1), min(r0 + 1, rows - 1)
    fc, fr = min(max(col - c0, 0.0), 1.0), min(max(row - r0, 0.0), 1.0)
    v = raster.values
    corners = (v[r0, c0], v[r0, c1], v[r1, c0], v[r1, c1])
    if not all(np.isfinite(corners)):
        nearest = v[int(round(min(max(row, 0), rows - 1))), int(round(min(max(col, 0), cols - 1)))]
        return float(nearest) if np.isfinite(nearest) else None
    top = corners[0] * (1 - fc) + corners[1] * fc
    bottom = corners[2] * (1 - fc) + corners[3] * fc
    return float(top * (1 - fr) + bottom * fr)


def profile(raster: Raster, points: list[tuple[float, float]], samples: int = 200) -> dict:
    """Elevations along a polyline of (x, y) vertices: distance (m), value, gain / loss, extremes."""
    from engine.formats.geodata.measure import climbs, haversine_m

    if len(points) < 2:
        raise GeographyError("a profile needs at least two points")
    samples = max(2, min(5000, int(samples)))
    lengths = []
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        lengths.append(haversine_m(y1, x1, y2, x2) if raster.geographic else math.hypot(x2 - x1, y2 - y1))
    total = sum(lengths) or 1.0
    rows = []
    for k in range(samples):
        target = total * k / (samples - 1)
        run = 0.0
        for (x1, y1), (x2, y2), length in zip(points, points[1:], lengths):
            if run + length >= target or (x2, y2) == points[-1]:
                f = 0.0 if length == 0 else min(1.0, (target - run) / length)
                x, y = x1 + (x2 - x1) * f, y1 + (y2 - y1) * f
                break
            run += length
        rows.append((target, x, y, value_at(raster, x, y)))
    values = [r[3] for r in rows]
    known = [v for v in values if v is not None]
    if not known:
        raise GeographyError("the line is outside the grid (or only on no-data cells)")
    gain, loss = climbs(values)
    highest = max(rows, key=lambda r: r[3] if r[3] is not None else -1e18)
    lowest = min(rows, key=lambda r: r[3] if r[3] is not None else 1e18)
    return {"length_m": round(total, 1), "samples": samples, "gain_m": round(gain, 1), "loss_m": round(loss, 1),
            "start": round(known[0], 1), "end": round(known[-1], 1),
            "highest": {"value": round(highest[3], 1), "at_m": round(highest[0], 1), "x": highest[1], "y": highest[2]},
            "lowest": {"value": round(lowest[3], 1), "at_m": round(lowest[0], 1), "x": lowest[1], "y": lowest[2]},
            "rows": [(round(d, 1), None if v is None else round(v, 2)) for d, _, _, v in rows],
            "method": "bilinear sampling, straight segments between the vertices, haversine distances"}


def _gradients(raster: Raster) -> tuple[np.ndarray, np.ndarray]:
    """dz/dx (towards east) and dz/dy (south row minus north row, as in Horn's / ESRI's formulas), per metre."""
    z = np.pad(raster.values, 1, mode="edge")
    a, b, c = z[:-2, :-2], z[:-2, 1:-1], z[:-2, 2:]
    d, f = z[1:-1, :-2], z[1:-1, 2:]
    g, h, i = z[2:, :-2], z[2:, 1:-1], z[2:, 2:]
    dxm, dym = raster.cell_metres()
    dzdx = ((c + 2 * f + i) - (a + 2 * d + g)) / (8 * dxm[:, None])
    dzdy = ((g + 2 * h + i) - (a + 2 * b + c)) / (8 * dym)
    return dzdx, dzdy


def slope_aspect(raster: Raster) -> tuple[np.ndarray, np.ndarray]:
    """Slope (degrees) and aspect (compass degrees the slope FACES, NaN on flat cells)."""
    dzdx, dzdy = _gradients(raster)
    slope = np.degrees(np.arctan(np.hypot(dzdx, dzdy)))
    math_angle = np.degrees(np.arctan2(dzdy, -dzdx))
    aspect = np.where(math_angle < 0, 90 - math_angle, np.where(math_angle > 90, 450 - math_angle, 90 - math_angle))
    aspect = np.where((dzdx == 0) & (dzdy == 0), np.nan, aspect % 360)
    return slope, aspect


def slope_summary(raster: Raster) -> dict:
    slope, aspect = slope_aspect(raster)
    valid = slope[np.isfinite(slope)]
    if not valid.size:
        raise GeographyError("no valid cells")
    classes = {}
    for low, high in zip(SLOPE_CLASSES, SLOPE_CLASSES[1:]):
        share = float(np.mean((valid >= low) & (valid < high))) * 100
        classes[f"{low}-{high}°"] = round(share, 2)
    facing = aspect[np.isfinite(aspect)]
    sectors = {}
    if facing.size:
        index = (((facing + 22.5) % 360) // 45).astype(int)
        for k, name in enumerate(ASPECTS):
            sectors[name] = round(float(np.mean(index == k)) * 100, 2)
    return {"slope_deg": {"mean": round(float(valid.mean()), 2), "median": round(float(np.median(valid)), 2),
                          "max": round(float(valid.max()), 2)},
            "slope_classes_pct": classes, "aspect_pct": sectors,
            "method": "Horn (1981) 3x3 gradients; aspect = compass direction the slope faces"}


def hillshade(raster: Raster, azimuth_deg: float = 315.0, altitude_deg: float = 45.0) -> np.ndarray:
    """0..255 shaded relief (ESRI's formula); NaN where there is no data."""
    dzdx, dzdy = _gradients(raster)
    zenith = math.radians(90 - float(altitude_deg))
    azimuth = math.radians((360 - float(azimuth_deg) + 90) % 360)
    slope = np.arctan(np.hypot(dzdx, dzdy))
    aspect = np.arctan2(dzdy, -dzdx)
    shade = 255 * (math.cos(zenith) * np.cos(slope) + math.sin(zenith) * np.sin(slope) * np.cos(azimuth - aspect))
    return np.clip(shade, 0, 255)


def ndvi(red: Raster, nir: Raster) -> tuple[np.ndarray, dict]:
    if red.shape != nir.shape:
        raise GeographyError(f"the red and near-infrared bands differ in size ({red.shape} vs {nir.shape}): use bands "
                             "of the same resolution (Sentinel-2 B04 / B08 at 10 m, Landsat 8-9 B4 / B5)")
    total = nir.values + red.values
    with np.errstate(divide="ignore", invalid="ignore"):
        index = np.where(total != 0, (nir.values - red.values) / total, np.nan)
    valid = index[np.isfinite(index)]
    if not valid.size:
        raise GeographyError("no valid cells")
    classes = {"water / non-vegetated (< 0)": float(np.mean(valid < 0)),
               "bare soil, rock, built-up (0-0.2)": float(np.mean((valid >= 0) & (valid < 0.2))),
               "sparse vegetation (0.2-0.5)": float(np.mean((valid >= 0.2) & (valid < 0.5))),
               "dense vegetation (>= 0.5)": float(np.mean(valid >= 0.5))}
    return index, {"mean": round(float(valid.mean()), 4), "median": round(float(np.median(valid)), 4),
                   "min": round(float(valid.min()), 4), "max": round(float(valid.max()), 4),
                   "classes_pct": {k: round(v * 100, 2) for k, v in classes.items()},
                   "method": "NDVI = (NIR - Red) / (NIR + Red) (Rouse et al. 1974); class limits are the usual "
                             "rules of thumb, not a land-cover classification"}


# --------------------------------------------------------------------------- #
# Hydrology
# --------------------------------------------------------------------------- #

_OFFSETS = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))


def fill_depressions(values: np.ndarray, epsilon: float = 1e-4) -> np.ndarray:
    """Priority-flood with epsilon (Barnes et al. 2014): every cell drains to an edge or a no-data cell."""
    rows, cols = values.shape
    filled = values.copy()
    seen = np.zeros(values.shape, dtype=bool)
    heap: list[tuple[float, int, int]] = []
    nodata = ~np.isfinite(values)
    seen[nodata] = True
    border = np.zeros(values.shape, dtype=bool)
    border[0, :] = border[-1, :] = border[:, 0] = border[:, -1] = True
    near_nodata = np.zeros(values.shape, dtype=bool)
    if nodata.any():
        padded = np.pad(nodata, 1, constant_values=False)
        for dr, dc in _OFFSETS:
            near_nodata |= padded[1 + dr:1 + dr + rows, 1 + dc:1 + dc + cols]
    for r, c in zip(*np.nonzero((border | near_nodata) & ~nodata)):
        heap.append((float(filled[r, c]), int(r), int(c)))
        seen[r, c] = True
    heapq.heapify(heap)
    flat = filled.ravel()
    seen_flat = seen.ravel()
    while heap:
        z, r, c = heapq.heappop(heap)
        for dr, dc in _OFFSETS:
            nr, nc = r + dr, c + dc
            if 0 <= nr < rows and 0 <= nc < cols:
                k = nr * cols + nc
                if not seen_flat[k]:
                    seen_flat[k] = True
                    if flat[k] <= z:
                        flat[k] = z + epsilon
                    heapq.heappush(heap, (float(flat[k]), nr, nc))
    return filled


def flow(raster: Raster, epsilon: float = 1e-4) -> dict:
    """Filled DEM, D8 receivers (flat index, -1 = outlet / edge) and flow accumulation (cells, self included)."""
    values = raster.values
    rows, cols = values.shape
    filled = fill_depressions(values, epsilon)
    dxm, dym = raster.cell_metres()
    padded = np.pad(filled, 1, constant_values=np.nan)
    best = np.zeros(values.shape)
    receiver = np.full(values.shape, -1, dtype=np.int64)
    index = np.arange(rows * cols).reshape(rows, cols)
    for dr, dc in _OFFSETS:
        neighbour = padded[1 + dr:1 + dr + rows, 1 + dc:1 + dc + cols]
        distance = np.sqrt((dc * dxm[:, None]) ** 2 + (dr * dym) ** 2)
        with np.errstate(invalid="ignore"):
            drop = (filled - neighbour) / distance
        better = np.isfinite(drop) & (drop > best)
        best = np.where(better, drop, best)
        target_rows = np.clip(np.arange(rows)[:, None] + dr, 0, rows - 1)
        target_cols = np.clip(np.arange(cols)[None, :] + dc, 0, cols - 1)
        receiver = np.where(better, index[target_rows, target_cols], receiver)
    receiver[~np.isfinite(values)] = -1
    flat_receiver = receiver.ravel()
    order = np.argsort(-np.nan_to_num(filled, nan=-np.inf).ravel(), kind="stable")
    accumulation = np.where(np.isfinite(values), 1.0, 0.0).ravel()
    for k in order.tolist():
        target = flat_receiver[k]
        if target >= 0:
            accumulation[target] += accumulation[k]
    return {"filled": filled, "receiver": flat_receiver, "accumulation": accumulation.reshape(rows, cols),
            "order": order}


def watershed(raster: Raster, outlet_x: float, outlet_y: float, snap_cells: int = 3,
              stream_threshold_cells: int | None = None) -> tuple[dict, dict]:
    """
    The catchment upstream of an outlet (snapped to the largest accumulation within snap_cells) and the stream
    network (accumulation >= threshold). Returns (summary, arrays for the drawing).
    """
    rows, cols = raster.shape
    col = int((float(outlet_x) - raster.x0) / raster.dx)
    row = int((raster.y0 - float(outlet_y)) / raster.dy)
    if not (0 <= row < rows and 0 <= col < cols):
        raise GeographyError("the outlet is outside the grid")
    result = flow(raster)
    acc = result["accumulation"]
    r0, r1 = max(0, row - snap_cells), min(rows, row + snap_cells + 1)
    c0, c1 = max(0, col - snap_cells), min(cols, col + snap_cells + 1)
    window = acc[r0:r1, c0:c1]
    wr, wc = np.unravel_index(int(np.argmax(window)), window.shape)
    outlet = (r0 + int(wr)) * cols + c0 + int(wc)
    inside = np.zeros(rows * cols, dtype=bool)
    inside[outlet] = True
    receiver = result["receiver"]
    for k in result["order"][::-1].tolist():          # downstream cells first: low filled elevation first
        target = receiver[k]
        if target >= 0 and inside[target]:
            inside[k] = True
    mask = inside.reshape(rows, cols)
    dxm, dym = raster.cell_metres()
    cell_area = dxm[:, None] * dym
    threshold = int(stream_threshold_cells or max(10, rows * cols // 100))
    streams = acc >= threshold
    stream_cells = int(np.count_nonzero(streams & mask))
    orow, ocol = divmod(outlet, cols)
    outlet_xy = (raster.x0 + (ocol + 0.5) * raster.dx, raster.y0 - (orow + 0.5) * raster.dy)
    elevations = raster.values[mask & np.isfinite(raster.values)]
    summary = {"outlet": {"x": round(outlet_xy[0], 7), "y": round(outlet_xy[1], 7), "snapped_cells": int(
        max(abs(orow - row), abs(ocol - col))), "accumulation_cells": int(acc[orow, ocol])},
        "catchment_area_km2": round(float((cell_area * mask).sum()) / 1e6, 4),
        "catchment_cells": int(mask.sum()),
        "elevation": {"min": round(float(elevations.min()), 1), "max": round(float(elevations.max()), 1),
                      "mean": round(float(elevations.mean()), 1)} if elevations.size else {},
        "stream_threshold_cells": threshold, "stream_cells_in_catchment": stream_cells,
        "approximate_stream_length_km": round(stream_cells * float(np.mean(dxm) + dym) / 2 / 1000, 3),
        "depressions_filled_cells": int(np.count_nonzero(result["filled"] > raster.values + 1e-9)),
        "method": "priority-flood filling with epsilon (Barnes et al. 2014), D8 steepest descent, flow accumulation; "
                  "streams = cells draining at least the threshold"}
    return summary, {"mask": mask, "streams": streams, "accumulation": acc}


# --------------------------------------------------------------------------- #
# Pictures
# --------------------------------------------------------------------------- #

def _ramp(values: np.ndarray, low: float, high: float, stops: list[tuple[float, tuple[int, int, int]]]) -> np.ndarray:
    span = (high - low) or 1.0
    f = np.clip((np.nan_to_num(values, nan=low) - low) / span, 0, 1)
    rgb = np.zeros(values.shape + (3,), dtype=np.float64)
    for (p0, c0), (p1, c1) in zip(stops, stops[1:]):
        part = (f >= p0) & (f <= p1)
        t = np.where(part, (f - p0) / ((p1 - p0) or 1), 0)
        for channel in range(3):
            rgb[..., channel] = np.where(part, c0[channel] + (c1[channel] - c0[channel]) * t, rgb[..., channel])
    rgb[~np.isfinite(values)] = (255, 255, 255)
    return rgb.astype(np.uint8)


def save_png(array: np.ndarray, target: Path, kind: str, extra: dict | None = None) -> Path:
    """Writes a picture of a computed grid: hillshade (grey), slope, ndvi, elevation or watershed (colour)."""
    from PIL import Image

    if kind == "hillshade":
        image = Image.fromarray(np.nan_to_num(array, nan=255).astype(np.uint8), "L")
    elif kind == "slope":
        image = Image.fromarray(_ramp(array, 0, 45, [(0, (26, 152, 80)), (0.33, (255, 255, 191)),
                                                     (0.66, (253, 174, 97)), (1, (215, 48, 39))]), "RGB")
    elif kind == "ndvi":
        image = Image.fromarray(_ramp(array, -0.2, 0.9, [(0, (120, 90, 50)), (0.2, (220, 200, 150)),
                                                         (0.5, (150, 200, 90)), (1, (0, 100, 30))]), "RGB")
    elif kind == "watershed":
        shade = np.nan_to_num(extra["hillshade"], nan=255).astype(np.float64)
        rgb = np.stack([shade, shade, shade], axis=-1)
        mask, streams = extra["mask"], extra["streams"]
        rgb[mask] = rgb[mask] * 0.55 + np.array([255, 180, 60]) * 0.45
        rgb[streams] = (30, 90, 220)
        image = Image.fromarray(rgb.clip(0, 255).astype(np.uint8), "RGB")
    else:
        finite = array[np.isfinite(array)]
        low, high = (float(finite.min()), float(finite.max())) if finite.size else (0.0, 1.0)
        image = Image.fromarray(_ramp(array, low, high, [(0, (40, 110, 60)), (0.4, (230, 220, 140)),
                                                         (0.75, (150, 100, 60)), (1, (250, 250, 250))]), "RGB")
    longest = max(image.size)
    if longest > 4000:
        image = image.resize((max(1, image.width * 4000 // longest), max(1, image.height * 4000 // longest)))
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, "PNG", optimize=True)
    return target
