"""
Whole-slide images (digital pathology, typically H&E): Aperio .svs, Hamamatsu .ndpi / .vms / .vmu, 3DHISTECH .mrxs,
Leica .scn, Ventana .bif, pyramidal TIFF and OME-TIFF.

Reading, in order of preference:
  openslide-python (+ the openslide library) when installed: every vendor format, properties, levels, thumbnail
  tifffile (in the engine's Python) for the TIFF-based formats (.svs, .ndpi, .scn, .bif, pyramidal TIFF / OME-TIFF)
  .mrxs / .vms / .vmu need openslide: without it an "install" message
Is a .tif a slide? Only when pyramidal: CarlEgid's own walk of the TIFF directories (classic and BigTIFF, at most
MAX_IFDS) looks for tiles plus SubIFDs or several tiled levels of decreasing size, or an Aperio description.

What is reported: vendor, level-0 dimensions, levels with their downsamples, microns per pixel, objective power, a
thumbnail PNG (from the pyramid, never from the label / macro images), the tissue fraction (Otsu threshold on the
HSV saturation of the thumbnail, near-white and near-black pixels excluded) and an H&E stain check on the tissue
pixels (Ruifrok-Johnston colour deconvolution: haematoxylin and eosin optical densities both present, and a purple-
to-pink hue profile). Both checks are approximate, measured on the thumbnail.

HEALTH DATA. A slide comes from a patient:
  - the associated "label" and "macro" images (photos of the glass slide: they can carry the patient's name and a
    barcode) are never read, saved or described beyond their names, unless the user explicitly asks
    (read_slide with associated_images); a thumbnail is always drawn from the tissue pyramid
  - slide properties that can hold identifiers (file names, barcodes, user, dates, free-text descriptions...) are
    masked in what the model sees (IDENTIFYING_KEYS); only a whitelist of technical properties is shown, unless the
    user asks to see them (show_identifiers)
  - the caller marks the chat as holding health data (engine/formats/health/privacy.py)
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from engine.formats.scientific_files import ScienceError

MAX_IFDS = 64
MAX_DESCRIPTION_BYTES = 64 * 1024
MAX_THUMBNAIL_SOURCE_PIXELS = 64 * 1024 * 1024        # a level larger than this is not decoded for the thumbnail
OPENSLIDE_ONLY = (".mrxs", ".vms", ".vmu")
MASKED = "present (masked)"
# property keys shown to the model (technical, no identifiers)
TECHNICAL_KEYS = re.compile(
    r"(^openslide\.(vendor|mpp-x|mpp-y|objective-power|level-count|bounds-[a-z]+|level\[\d+\]\.(width|height|"
    r"downsample|tile-width|tile-height)|quickhash-1|background-color)$)|(\.(appmag|mpp|mpp-x|mpp-y|"
    r"objectivemagnification|sourcelens|magnification|stripewidth|compression|imagewidth|imagelength|"
    r"bitspersample|samplesperpixel|photometricinterpretation)$)", re.IGNORECASE)
# property keys whose values may identify the patient or the case (masked unless the user asks)
IDENTIFYING_KEYS = re.compile(r"file ?name|barcode|label|user|patient|name|description|comment|reference|slide ?id|"
                              r"case|accession|specimen|date|time|title|subject|document|operator|owner|serial",
                              re.IGNORECASE)
H_E_STAINS = np.array([[0.650, 0.704, 0.286],          # haematoxylin (Ruifrok & Johnston 2001)
                       [0.072, 0.990, 0.105],          # eosin
                       [0.268, 0.570, 0.776]])         # DAB / residual
TIFF_TYPES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8, 17: 8, 18: 8}


# --------------------------------------------------------------------------- #
# TIFF directories (pure Python)
# --------------------------------------------------------------------------- #

@dataclass
class Directory:
    width: int = 0
    height: int = 0
    tiled: bool = False
    subifds: int = 0
    subfile_type: int = 0
    description: str = ""
    geo: bool = False                       # GeoTIFF tags: a map (a cloud-optimised GeoTIFF is pyramidal too)


GEOTIFF_TAGS = (33550, 33922, 34264, 34735)


def tiff_directories(path: Path) -> list[Directory]:
    """The first MAX_IFDS image directories of a TIFF / BigTIFF file ([] when it is not a TIFF; the directories read
    before a damaged one when the file is damaged: inspect_file asks this for every .tif, it must never raise)."""
    directories: list[Directory] = []
    try:
        return _tiff_directories(path, directories)
    except (OSError, struct.error, ValueError, OverflowError):
        return directories


def _tiff_directories(path: Path, directories: list[Directory]) -> list[Directory]:
    with open(path, "rb") as handle:
        head = handle.read(16)
        if head[:2] == b"II":
            order = "<"
        elif head[:2] == b"MM":
            order = ">"
        else:
            return []
        magic = struct.unpack_from(order + "H", head, 2)[0]
        if magic == 42:
            big, offset = False, struct.unpack_from(order + "I", head, 4)[0]
        elif magic == 43:
            big, offset = True, struct.unpack_from(order + "Q", head, 8)[0]
        else:
            return []
        seen: set[int] = set()
        while offset and offset not in seen and len(directories) < MAX_IFDS:
            seen.add(offset)
            handle.seek(offset)
            raw = handle.read(8 if big else 2)
            if len(raw) < (8 if big else 2):
                break
            count = struct.unpack(order + ("Q" if big else "H"), raw)[0]
            if count > 4096:
                break
            size = 20 if big else 12
            entries = handle.read(count * size)
            directory = Directory()
            for at in range(0, len(entries) - size + 1, size):
                if big:
                    tag, kind, number = struct.unpack_from(order + "HHQ", entries, at)
                    inline, value_at = entries[at + 12:at + 20], at + 12
                else:
                    tag, kind, number = struct.unpack_from(order + "HHI", entries, at)
                    inline, value_at = entries[at + 8:at + 12], at + 8
                width = TIFF_TYPES.get(kind, 1) * number
                if tag in (256, 257, 254, 322):
                    if kind == 3:
                        value = struct.unpack_from(order + "H", inline, 0)[0]
                    elif kind == 16:
                        value = struct.unpack_from(order + "Q", inline, 0)[0]
                    else:
                        value = struct.unpack_from(order + "I", inline, 0)[0]
                    if tag == 256:
                        directory.width = value
                    elif tag == 257:
                        directory.height = value
                    elif tag == 254:
                        directory.subfile_type = value
                    else:
                        directory.tiled = True
                elif tag == 330:
                    directory.subifds = number
                elif tag in GEOTIFF_TAGS:
                    directory.geo = True
                elif tag == 270 and kind == 2:
                    if width <= (8 if big else 4):
                        text = inline[:width]
                    else:
                        pointer = struct.unpack_from(order + ("Q" if big else "I"), entries, value_at)[0]
                        here = handle.tell()
                        handle.seek(pointer)
                        text = handle.read(min(width, MAX_DESCRIPTION_BYTES))
                        handle.seek(here)
                    directory.description = text.split(b"\x00", 1)[0].decode("latin-1", errors="replace")
            directories.append(directory)
            raw = handle.read(8 if big else 4)
            if len(raw) < (8 if big else 4):
                break
            offset = struct.unpack(order + ("Q" if big else "I"), raw)[0]
    return directories


def is_pyramidal_tiff(path: Path) -> bool:
    directories = tiff_directories(path)
    if not directories:
        return False
    if directories[0].description.startswith("Aperio"):
        return True
    if directories[0].geo:
        return False                                  # a map, not a slide
    if any(d.tiled and d.subifds for d in directories):
        return True                                   # OME-TIFF / vips pyramids: the levels in SubIFDs
    widths = [d.width for d in directories if d.tiled]
    return len(widths) >= 2 and widths[0] >= 2 * min(widths[1:])


# --------------------------------------------------------------------------- #
# Slide
# --------------------------------------------------------------------------- #

@dataclass
class Slide:
    reader: str
    vendor: str
    dimensions: tuple[int, int]
    levels: list[tuple[int, int, float]] = field(default_factory=list)       # width, height, downsample
    mpp: tuple[float | None, float | None] = (None, None)
    objective: str = ""
    properties: dict = field(default_factory=dict)
    associated: list[str] = field(default_factory=list)                      # names only
    thumbnail: np.ndarray | None = None                                     # RGB uint8
    notes: list[str] = field(default_factory=list)


def _float(value) -> float | None:
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _openslide():
    try:
        import openslide  # type: ignore
    except (ImportError, OSError):                  # OSError: the Python package without the C library
        return None
    return openslide


def read_with_openslide(path: Path, thumbnail_px: int) -> Slide | None:
    openslide = _openslide()
    if openslide is None:
        return None
    try:
        handle = openslide.OpenSlide(str(path))
    except Exception as exc:                        # OpenSlideUnsupportedFormatError, OpenSlideError
        if path.suffix.lower() in OPENSLIDE_ONLY:
            raise ScienceError(f"openslide could not open the slide: {exc}") from exc
        return None
    with handle:
        properties = {str(k): str(v) for k, v in handle.properties.items()}
        slide = Slide(reader=f"openslide {getattr(openslide, '__library_version__', '')}".strip(),
                      vendor=properties.get("openslide.vendor", "unknown"), dimensions=tuple(handle.dimensions),
                      properties=properties)
        slide.levels = [(int(w), int(h), float(d)) for (w, h), d in zip(handle.level_dimensions,
                                                                         handle.level_downsamples)]
        slide.mpp = (_float(properties.get("openslide.mpp-x")), _float(properties.get("openslide.mpp-y")))
        slide.objective = properties.get("openslide.objective-power", "")
        slide.associated = sorted(handle.associated_images.keys())          # names only: never their pixels
        if thumbnail_px > 0:
            slide.thumbnail = np.asarray(handle.get_thumbnail((thumbnail_px, thumbnail_px)).convert("RGB"))
    return slide


def _svs_values(description: str) -> dict[str, str]:
    values = {}
    for part in description.split("|")[1:]:
        if "=" in part:
            key, value = part.split("=", 1)
            values[f"aperio.{key.strip()}"] = value.strip()
    return values


def _to_rgb(array: np.ndarray, axes: str) -> np.ndarray | None:
    """An RGB uint8 image from a level's array, whatever its axis order (YXS, CYX, YX...)."""
    axes = axes.upper()
    data = np.asarray(array)
    for axis in "TZQ":                               # time / depth / unknown axes: the first plane
        while axis in axes:
            index = axes.index(axis)
            data = np.take(data, 0, axis=index)
            axes = axes[:index] + axes[index + 1:]
    if "C" in axes and "S" not in axes:
        data = np.moveaxis(data, axes.index("C"), -1)
        axes = axes.replace("C", "") + "S"
    if axes == "YX":
        data = np.stack([data] * 3, axis=-1)
    elif axes != "YXS":
        return None
    if data.shape[-1] == 1:
        data = np.repeat(data, 3, axis=-1)
    data = data[..., :3]
    if data.shape[-1] < 3:
        data = np.concatenate([data, np.zeros(data.shape[:-1] + (3 - data.shape[-1],), dtype=data.dtype)], axis=-1)
    if data.dtype != np.uint8:
        top = float(np.percentile(data, 99.5)) or 1.0
        data = np.clip(data.astype(float) / top * 255, 0, 255).astype(np.uint8)
    return data


def read_with_tifffile(path: Path, thumbnail_px: int) -> Slide:
    try:
        import tifffile  # type: ignore
    except ImportError as exc:
        raise ScienceError("whole-slide images need tifffile or openslide-python in the engine's Python "
                           "(pip install tifffile, or openslide-python openslide-bin)") from exc
    from PIL import Image

    with tifffile.TiffFile(path) as tif:
        if not tif.series:
            raise ScienceError("no image series in the TIFF file")
        series = tif.series[0]
        levels = list(getattr(series, "levels", None) or [series])
        first_page = tif.pages[0]
        description = str(getattr(first_page, "description", "") or "")
        vendor = ("aperio" if getattr(tif, "is_svs", False) else "hamamatsu" if getattr(tif, "is_ndpi", False)
                  else "leica" if getattr(tif, "is_scn", False) else "ome-tiff" if getattr(tif, "is_ome", False)
                  else "generic-tiff")
        properties = {"tiff.ImageDescription": description[:MAX_DESCRIPTION_BYTES]} if description else {}
        if vendor == "aperio":
            properties.update(_svs_values(description))
        base_axes = series.axes.upper()
        def size(level) -> tuple[int, int]:
            shape = dict(zip(level.axes.upper(), level.shape))
            return int(shape.get("X", 0)), int(shape.get("Y", 0))
        width, height = size(levels[0])
        slide = Slide(reader=f"tifffile {tifffile.__version__}", vendor=vendor, dimensions=(width, height),
                      properties=properties)
        slide.levels = [(*size(level), (width / size(level)[0]) if size(level)[0] else 0.0) for level in levels]
        mpp = _float(properties.get("aperio.MPP"))
        if mpp is None:
            tags = first_page.tags
            resolution, unit = tags.get("XResolution"), tags.get("ResolutionUnit")
            if resolution is not None and unit is not None:
                numerator, denominator = resolution.value if isinstance(resolution.value, tuple) else (resolution.value, 1)
                per_unit = float(numerator) / float(denominator or 1)
                micrometres = {2: 25400.0, 3: 10000.0}.get(int(getattr(unit.value, "value", unit.value)))
                if per_unit > 0 and micrometres:
                    mpp = micrometres / per_unit
        if mpp is None and vendor == "ome-tiff":
            match = re.search(r'PhysicalSizeX="([0-9.eE+-]+)"', tif.ome_metadata or "")
            mpp = _float(match.group(1)) if match else None
        slide.mpp = (mpp, mpp)
        objective = properties.get("aperio.AppMag", "")
        if not objective and vendor == "hamamatsu":
            objective = str((getattr(first_page, "ndpi_tags", None) or {}).get("Magnification", "") or "")
        if not objective and vendor == "ome-tiff":
            match = re.search(r'NominalMagnification="([0-9.]+)"', tif.ome_metadata or "")
            objective = match.group(1) if match else ""
        slide.objective = objective
        slide.associated = [str(s.name or s.kind or f"series {i}") for i, s in enumerate(tif.series[1:], 1)]
        if thumbnail_px > 0:
            fitting = [level for level in levels if size(level)[0] * size(level)[1] <= MAX_THUMBNAIL_SOURCE_PIXELS]
            if not fitting:
                slide.notes.append("no level small enough for a thumbnail")
            else:
                larger = [level for level in fitting if max(size(level)) >= thumbnail_px]
                level = min(larger, key=lambda lv: size(lv)[0]) if larger else max(fitting, key=lambda lv: size(lv)[0])
                rgb = _to_rgb(level.asarray(), level.axes or base_axes)
                if rgb is None:
                    slide.notes.append(f"thumbnail not drawn (axes {level.axes})")
                else:
                    image = Image.fromarray(rgb)
                    image.thumbnail((thumbnail_px, thumbnail_px), Image.Resampling.LANCZOS)
                    slide.thumbnail = np.asarray(image.convert("RGB"))
    return slide


def read_slide(path: Path, thumbnail_px: int = 1024) -> Slide:
    try:
        return _read_slide(path, thumbnail_px)
    except (ScienceError, MemoryError):
        raise
    except Exception as exc:                          # noqa: BLE001 - a damaged file inside tifffile / openslide
        raise ScienceError(f"the slide could not be read ({type(exc).__name__}: {exc})") from exc


def _read_slide(path: Path, thumbnail_px: int) -> Slide:
    slide = read_with_openslide(path, thumbnail_px)
    if slide is not None and slide.vendor == "generic-tiff":
        # openslide's generic TIFF reader ignores SubIFD pyramids and OME metadata: tifffile reads them
        try:
            return read_with_tifffile(path, thumbnail_px)
        except Exception:                             # tifffile could not: openslide's reading stands
            return slide
    if slide is not None:
        return slide
    if path.suffix.lower() in OPENSLIDE_ONLY:
        raise ScienceError(f"{path.suffix} slides need openslide (pip install openslide-python openslide-bin); "
                           "tifffile cannot read this vendor format")
    return read_with_tifffile(path, thumbnail_px)


# --------------------------------------------------------------------------- #
# Associated images (only when the user asks)
# --------------------------------------------------------------------------- #

def associated_image(path: Path, name: str) -> np.ndarray:
    """The pixels of an associated image (label, macro, thumbnail...). Call ONLY on the user's explicit request."""
    openslide = _openslide()
    wanted = name.strip().lower()
    if openslide is not None:
        try:
            with openslide.OpenSlide(str(path)) as handle:
                for key, image in handle.associated_images.items():
                    if key.lower() == wanted:
                        return np.asarray(image.convert("RGB"))
        except Exception as exc:
            if path.suffix.lower() in OPENSLIDE_ONLY:
                raise ScienceError(f"openslide could not open the slide: {exc}") from exc
    try:
        import tifffile  # type: ignore
    except ImportError as exc:
        raise ScienceError("tifffile or openslide is needed to read associated images") from exc
    with tifffile.TiffFile(path) as tif:
        for series in tif.series[1:]:
            if str(series.name or series.kind or "").lower() == wanted:
                rgb = _to_rgb(series.asarray(), series.axes)
                if rgb is not None:
                    return rgb
    raise ScienceError(f"no associated image named {name!r} in the slide")


# --------------------------------------------------------------------------- #
# Measures on the thumbnail
# --------------------------------------------------------------------------- #

def otsu(values: np.ndarray) -> float:
    histogram, edges = np.histogram(values, bins=256, range=(0, 256))
    total = histogram.sum()
    if total == 0:
        return 0.0
    centers = (edges[:-1] + edges[1:]) / 2
    weight = np.cumsum(histogram)
    mean = np.cumsum(histogram * centers)
    background, foreground = weight, total - weight
    with np.errstate(divide="ignore", invalid="ignore"):
        between = (mean[-1] * background / total - mean) ** 2 / (background * foreground)
    between = np.nan_to_num(between)
    return float(centers[int(np.argmax(between))])


def tissue_mask(rgb: np.ndarray) -> tuple[np.ndarray, float]:
    from PIL import Image

    hsv = np.asarray(Image.fromarray(rgb).convert("HSV"))
    saturation, value = hsv[..., 1].astype(float), hsv[..., 2].astype(float)
    threshold = max(otsu(saturation), 15.0)
    mask = (saturation > threshold) & (value > 30) & (value < 250)
    return mask, threshold


def stain_check(rgb: np.ndarray, mask: np.ndarray) -> dict:
    """H&E-like colour profile of the tissue pixels: deconvolution concentrations and hue shares."""
    from PIL import Image

    pixels = rgb[mask].astype(float)
    if pixels.shape[0] < 50:
        return {"verdict": "unknown", "reason": "too little tissue in the thumbnail"}
    stains = H_E_STAINS / np.linalg.norm(H_E_STAINS, axis=1, keepdims=True)
    density = -np.log10((pixels + 1) / 256)
    concentrations = density @ np.linalg.inv(stains)
    haematoxylin, eosin = float(np.median(concentrations[:, 0])), float(np.median(concentrations[:, 1]))
    hue = np.asarray(Image.fromarray(rgb).convert("HSV"))[..., 0][mask].astype(float) * 360 / 255
    purple_pink = float(np.mean((hue >= 250) | (hue <= 25)))
    brown = float(np.mean((hue > 15) & (hue < 50)))
    h_e = haematoxylin > 0.03 and eosin > 0.03 and purple_pink >= 0.6
    verdict = "yes" if h_e else ("uncertain" if purple_pink >= 0.4 else "no")
    return {"verdict": verdict, "haematoxylin": haematoxylin, "eosin": eosin, "purple_pink": purple_pink,
            "brown": brown}


# --------------------------------------------------------------------------- #
# Description
# --------------------------------------------------------------------------- #

def visible_properties(properties: dict, show_identifiers: bool) -> tuple[list[str], list[str]]:
    """(lines shown, names of the masked keys)."""
    shown, masked = [], []
    for key, value in sorted(properties.items()):
        if key.startswith("openslide.associated."):
            continue                                  # sizes of the associated images: nothing to show
        if show_identifiers:
            shown.append(f"{key} = {str(value)[:200]}")
        elif TECHNICAL_KEYS.search(key) and not IDENTIFYING_KEYS.search(key.split(".")[-1]):
            shown.append(f"{key} = {str(value)[:80]}")
        elif IDENTIFYING_KEYS.search(key):
            masked.append(key)
    return shown, masked


def describe(path: Path, outputs: Path | None, thumbnail_px: int = 1024, show_identifiers: bool = False,
             listed_properties: int = 40) -> tuple[str, list[Path]]:
    from engine.formats.scientific_files.plot import save_image, unique_output

    slide = read_slide(path, thumbnail_px if outputs is not None else 0)
    width, height = slide.dimensions
    lines = [f"Whole-slide image {path.name} (read with {slide.reader}): vendor {slide.vendor}, "
             f"{width:,} x {height:,} pixels at level 0"]
    if slide.levels:
        lines.append(f"Levels: {len(slide.levels)}: " + "; ".join(
            f"{w:,}x{h:,} (/{d:.4g})" for w, h, d in slide.levels[:12]))
    mpp_x, mpp_y = slide.mpp
    if mpp_x:
        lines.append(f"Microns per pixel: {mpp_x:.4g}" + (f" x {mpp_y:.4g}" if mpp_y and abs(mpp_y - mpp_x) > 1e-6 else "")
                     + f" (field {width * mpp_x / 1000:.1f} x {height * (mpp_y or mpp_x) / 1000:.1f} mm)")
    else:
        lines.append("Microns per pixel: not stated")
    lines.append(f"Objective power: {slide.objective or 'not stated'}")
    if slide.associated:
        lines.append(f"Associated images: {', '.join(slide.associated)} (not read: the label and macro images can "
                     "show the patient's name or barcode; read_slide with associated_images opens one only when the "
                     "user explicitly asks)")
    shown, masked = visible_properties(slide.properties, show_identifiers)
    if shown:
        lines.append("Properties: " + "; ".join(shown[:listed_properties])
                     + (f"; ... {len(shown) - listed_properties} more" if len(shown) > listed_properties else ""))
    if masked:
        lines.append(f"Properties that may identify the patient or the case: {MASKED} ({', '.join(masked[:20])}); "
                     "shown only when the user asks (read_slide with show_identifiers)")
    files: list[Path] = []
    if slide.thumbnail is not None and outputs is not None:
        mask, threshold = tissue_mask(slide.thumbnail)
        stain = stain_check(slide.thumbnail, mask)
        target = save_image(slide.thumbnail, unique_output(outputs, f"{path.stem}_thumbnail", ".png"), thumbnail_px)
        files.append(target)
        lines.append(f"Thumbnail ({slide.thumbnail.shape[1]}x{slide.thumbnail.shape[0]}, from the tissue pyramid): {target}")
        lines.append(f"Tissue fraction (approximate, thumbnail): {100 * float(mask.mean()):.1f}% "
                     f"(saturation threshold {threshold:.0f}, Otsu)")
        if stain["verdict"] == "unknown":
            lines.append(f"H&E stain check: unknown ({stain['reason']})")
        else:
            lines.append(f"H&E-like colour profile: {stain['verdict']} (approximate, thumbnail: haematoxylin OD "
                         f"{stain['haematoxylin']:.2f}, eosin OD {stain['eosin']:.2f}, purple-pink hues "
                         f"{100 * stain['purple_pink']:.0f}% of tissue pixels"
                         + (f", brown {100 * stain['brown']:.0f}% (IHC / DAB?)" if stain["brown"] > 0.3 else "") + ")")
    lines += [f"({note})" for note in slide.notes]
    return "\n".join(lines), files


def short_description(path: Path) -> str:
    slide = read_slide(path, 0)
    width, height = slide.dimensions
    text = f"Whole-slide image ({slide.vendor}): {width:,}x{height:,}, {len(slide.levels)} levels"
    if slide.mpp[0]:
        text += f", {slide.mpp[0]:.3g} µm/px"
    if slide.objective:
        text += f", {slide.objective}x"
    return text
