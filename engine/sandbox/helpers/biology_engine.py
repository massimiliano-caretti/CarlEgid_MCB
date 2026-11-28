"""
Helper run in the agent's Python environment (not in the engine): the image, electrophysiology and species-
identification work of the Biology agent (engine/domains/science/biology/tools/). NumPy, scikit-image, tifffile, Pillow and the
optional libraries (Cellpose, StarDist, bioio / aicsimageio, pyabf, pynwb, birdnetlib, pybioclip) live in the agent
environment, so the engine runs this script in the task sandbox (network OFF: models already on this computer only,
nothing is downloaded) with one JSON request and reads one JSON answer back.

Request: {"operation": ..., "args": {...}, "path": input file, "outputs": folder for the files}
Answer (last stdout line): "CARLEGID_BIO_RESULT {json}" = {"ok", "result", "notes", "files", "error", "missing",
          "method"}; "missing" names the optional library that would be needed (the engine turns it into the install
          hint for this operating system).

Operations:
  image_info       dimensions, channels, pixel size, data type of a microscopy image (OME-TIFF / TIFF / LSM with
                   tifffile; CZI / LIF / ND2 / OIB / VSI with bioio or aicsimageio when installed) + a preview PNG
  count_cells      segmentation and count of cells / nuclei: Cellpose or StarDist when installed and their models are
                   already on this computer, else scikit-image (Otsu threshold + distance-transform watershed); per
                   object area, equivalent diameter and mean intensity; an outline overlay PNG and a CSV
  count_colonies   colonies on a plate photo: Laplacian-of-Gaussian blob detection (scikit-image) inside the dish
  ephys            ABF (pyabf) / NWB (pynwb) recordings: sweeps, channels, sampling rate, units, protocol, per-sweep
                   statistics; a PNG of the first sweeps
  birdsong         BirdNET (birdnetlib) on a WAV / FLAC / MP3 recording: species detections with confidence and time
  identify_photo   BioCLIP (pybioclip) on a photo of a plant / animal / fungus: ranked taxa with scores
Files are written only into "outputs" and never overwrite (a free name). Results are HYPOTHESES with scores.

Usage:
    python biology_engine.py '<json request>'
"""

from __future__ import annotations

import csv
import json
import os
import re
import sys

MARKER = "CARLEGID_BIO_RESULT "


def reply(payload: dict) -> None:
    print(MARKER + json.dumps(payload, ensure_ascii=False, default=str))


class Missing(Exception):
    """An optional library that this operation needs is not installed (args: dependency key, text)."""


def free_path(folder: str, stem: str, suffix: str) -> str:
    os.makedirs(folder, exist_ok=True)
    stem = re.sub(r"[^\w\-]+", "_", stem).strip("_")[:60] or "biology"
    candidate, number = os.path.join(folder, stem + suffix), 2
    while os.path.exists(candidate):
        candidate, number = os.path.join(folder, f"{stem}_{number}{suffix}"), number + 1
    return candidate


def stem_of(path: str) -> str:
    name = os.path.basename(path)
    for suffix in (".ome.tiff", ".ome.tif"):
        if name.lower().endswith(suffix):
            return name[: -len(suffix)]
    return os.path.splitext(name)[0]


# --------------------------------------------------------------------------- #
# Images
# --------------------------------------------------------------------------- #

TIFF_LIKE = (".tif", ".tiff", ".lsm", ".ome.tif", ".ome.tiff", ".btf")
PLAIN = (".png", ".jpg", ".jpeg", ".bmp", ".webp")


def load_image(path: str) -> tuple[object, dict]:
    """(array with axes as in info["axes"], info) — never downloads anything."""
    import numpy as np

    lower = path.lower()
    info: dict = {"reader": "", "axes": "", "pixel_size_um": None, "channels": []}
    if lower.endswith(PLAIN):
        from PIL import Image

        with Image.open(path) as image:
            array = np.asarray(image.convert("RGB") if image.mode not in ("L", "I;16", "I") else image)
        info.update(reader="Pillow", axes="YXS" if array.ndim == 3 else "YX")
        return array, info
    if lower.endswith(TIFF_LIKE):
        import tifffile

        with tifffile.TiffFile(path) as tif:
            series = tif.series[0]
            array = series.asarray()
            info.update(reader="tifffile", axes=series.axes)
            if tif.ome_metadata:
                match = re.search(r'PhysicalSizeX="([\d.eE+-]+)"', tif.ome_metadata)
                if match:
                    info["pixel_size_um"] = float(match.group(1))
                info["channels"] = re.findall(r'<Channel[^>]*Name="([^"]*)"', tif.ome_metadata)
            elif tif.lsm_metadata:
                size = tif.lsm_metadata.get("VoxelSizeX")
                info["pixel_size_um"] = float(size) * 1e6 if size else None
        return array, info
    for module_name in ("bioio", "aicsimageio"):
        try:
            module = __import__(module_name)
        except ImportError:
            continue
        image = module.BioImage(path) if module_name == "bioio" else module.AICSImage(path)
        array = image.data
        info.update(reader=module_name, axes="TCZYX", channels=list(image.channel_names or []))
        sizes = image.physical_pixel_sizes
        info["pixel_size_um"] = float(sizes.X) if sizes and sizes.X else None
        return array, info
    raise Missing("bioio", "this microscopy format (CZI / LIF / ND2 / OIB / VSI) needs bioio or aicsimageio "
                           "with its reader plugin")


def plane(array, axes: str, channel: int = 0):
    """A 2-D float plane: the chosen channel, maximum projection over Z, first time point."""
    import numpy as np

    data = np.asarray(array)
    axes = axes or ""
    if len(axes) != data.ndim:
        axes = "YX" if data.ndim == 2 else ("YXS" if data.ndim == 3 and data.shape[-1] in (3, 4) else "")
        if not axes:
            raise ValueError(f"cannot tell the axes of an array with shape {data.shape}")
    for axis in ("T",):
        if axis in axes:
            data = np.take(data, 0, axis=axes.index(axis))
            axes = axes.replace(axis, "")
    for axis in ("C", "S"):
        if axis in axes:
            count = data.shape[axes.index(axis)]
            if axis == "S" and count in (3, 4) and "C" not in axes and channel < 0:
                data = data[..., :3].mean(axis=-1)
            else:
                data = np.take(data, min(max(channel, 0), count - 1), axis=axes.index(axis))
            axes = axes.replace(axis, "")
    if "Z" in axes:
        data = data.max(axis=axes.index("Z"))
        axes = axes.replace("Z", "")
    while data.ndim > 2:
        data = data[0]
    return data.astype("float64")


def save_png(data, path: str) -> None:
    import numpy as np
    from PIL import Image

    array = np.asarray(data, dtype="float64")
    low, high = np.percentile(array, (0.5, 99.5)) if array.size else (0, 1)
    scaled = np.clip((array - low) / (high - low if high > low else 1), 0, 1)
    Image.fromarray((scaled * 255).astype("uint8")).save(path)


def image_info(path: str, args: dict, outputs: str) -> dict:
    import numpy as np

    array, info = load_image(path)
    data = np.asarray(array)
    preview = free_path(outputs, stem_of(path) + "_preview", ".png")
    save_png(plane(data, info["axes"], int(args.get("channel") or 0)), preview)
    return {"result": {"shape": list(data.shape), "axes": info["axes"], "dtype": str(data.dtype),
                       "pixel_size_um": info["pixel_size_um"], "channels": info["channels"],
                       "min": float(data.min()), "max": float(data.max())},
            "files": [preview], "method": info["reader"]}


def _segment_cellpose(image, diameter):
    try:
        from cellpose import models
    except ImportError:
        return None
    model = models.CellposeModel(gpu=False) if hasattr(models, "CellposeModel") else models.Cellpose(gpu=False)
    result = model.eval(image, diameter=diameter or None)
    return result[0], "Cellpose"


def _segment_stardist(image):
    try:
        from csbdeep.utils import normalize
        from stardist.models import StarDist2D
    except ImportError:
        return None
    labels, _ = StarDist2D.from_pretrained("2D_versatile_fluo").predict_instances(normalize(image))
    return labels, "StarDist (2D_versatile_fluo)"


def _segment_classic(image, min_size: int, dark: bool):
    import numpy as np
    from scipy import ndimage as ndi
    from skimage import feature, filters, measure, morphology, segmentation

    smooth = filters.gaussian(image, sigma=1.0, preserve_range=True)
    threshold = filters.threshold_otsu(smooth)
    mask = smooth < threshold if dark else smooth > threshold
    mask = morphology.remove_small_objects(ndi.binary_fill_holes(mask), max(1, min_size))
    distance = ndi.distance_transform_edt(mask)
    peaks = feature.peak_local_max(distance, min_distance=max(2, int(np.sqrt(min_size))), labels=measure.label(mask),
                                   exclude_border=False)
    markers = np.zeros_like(distance, dtype=int)
    markers[tuple(peaks.T)] = np.arange(1, len(peaks) + 1)
    labels = segmentation.watershed(-distance, markers, mask=mask)
    return labels, f"scikit-image (Gaussian sigma 1, Otsu threshold {threshold:.4g}, distance-transform watershed)"


def count_cells(path: str, args: dict, outputs: str) -> dict:
    import numpy as np
    from skimage import measure, segmentation

    array, info = load_image(path)
    image = plane(array, info["axes"], int(args.get("channel") or 0))
    method = str(args.get("method") or "auto")
    notes, result = [], None
    if method in ("auto", "cellpose"):
        try:
            result = _segment_cellpose(image, args.get("diameter_px"))
        except Exception as exc:                          # model not on this computer, offline sandbox...
            notes.append(f"Cellpose not used: {str(exc)[:200]}")
        if result is None and method == "cellpose":
            raise Missing("cellpose", "Cellpose is not installed in the agent environment")
    if result is None and method in ("auto", "stardist"):
        try:
            result = _segment_stardist(image)
        except Exception as exc:
            notes.append(f"StarDist not used: {str(exc)[:200]}")
        if result is None and method == "stardist":
            raise Missing("stardist", "StarDist is not installed in the agent environment")
    if result is None:
        result = _segment_classic(image, int(args.get("min_size_px") or 30), bool(args.get("dark_objects")))
    labels, used = result
    labels = np.asarray(labels).astype(int)
    pixel = info["pixel_size_um"] or args.get("pixel_size_um")
    regions = measure.regionprops(labels, intensity_image=image)
    min_size = int(args.get("min_size_px") or 0)
    kept = [r for r in regions if r.area >= min_size]
    table = free_path(outputs, stem_of(path) + "_objects", ".csv")
    with open(table, "x", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["label", "area_px", "area_um2", "equivalent_diameter_px", "mean_intensity", "centroid_y",
                         "centroid_x"])
        for r in kept:
            writer.writerow([r.label, int(r.area), f"{r.area * float(pixel) ** 2:.4g}" if pixel else "",
                             f"{r.equivalent_diameter_area if hasattr(r, 'equivalent_diameter_area') else r.equivalent_diameter:.4g}",
                             f"{r.intensity_mean if hasattr(r, 'intensity_mean') else r.mean_intensity:.4g}",
                             f"{r.centroid[0]:.1f}", f"{r.centroid[1]:.1f}"])
    overlay = free_path(outputs, stem_of(path) + "_segmentation", ".png")
    from PIL import Image

    low, high = np.percentile(image, (0.5, 99.5))
    grey = (np.clip((image - low) / (high - low if high > low else 1), 0, 1) * 255).astype("uint8")
    rgb = np.stack([grey] * 3, axis=-1)
    rgb[segmentation.find_boundaries(labels)] = (255, 40, 40)
    Image.fromarray(rgb).save(overlay)
    areas = [r.area for r in kept]
    summary = {"count": len(kept), "median_area_px": float(np.median(areas)) if areas else 0,
               "pixel_size_um": pixel, "image_shape": list(image.shape)}
    if pixel and areas:
        summary["median_area_um2"] = float(np.median(areas)) * float(pixel) ** 2
    return {"result": summary, "files": [overlay, table], "notes": notes, "method": used}


def count_colonies(path: str, args: dict, outputs: str) -> dict:
    import numpy as np
    from skimage import color, feature, io as skio

    image = skio.imread(path)
    grey = color.rgb2gray(image[..., :3]) if image.ndim == 3 else image.astype(float) / max(1.0, float(image.max()))
    if args.get("dark_colonies"):
        grey = 1.0 - grey
    height, width = grey.shape
    yy, xx = np.mgrid[:height, :width]
    radius = float(args.get("dish_fraction") or 0.9) * min(height, width) / 2
    inside = (yy - height / 2) ** 2 + (xx - width / 2) ** 2 <= radius ** 2
    masked = np.where(inside, grey, 0)
    min_r, max_r = float(args.get("min_radius_px") or 3), float(args.get("max_radius_px") or 30)
    blobs = feature.blob_log(masked, min_sigma=min_r / 1.414, max_sigma=max_r / 1.414, num_sigma=10,
                             threshold=float(args.get("threshold") or 0.05))
    overlay = free_path(outputs, stem_of(path) + "_colonies", ".png")
    from PIL import Image, ImageDraw

    canvas = Image.fromarray((np.clip(grey, 0, 1) * 255).astype("uint8")).convert("RGB")
    draw = ImageDraw.Draw(canvas)
    for y, x, sigma in blobs:
        r = sigma * 1.414
        draw.ellipse([x - r, y - r, x + r, y + r], outline=(255, 40, 40), width=2)
    draw.ellipse([width / 2 - radius, height / 2 - radius, width / 2 + radius, height / 2 + radius],
                 outline=(40, 160, 255), width=2)
    canvas.save(overlay)
    return {"result": {"colonies": int(len(blobs)), "dish_radius_px": radius},
            "files": [overlay], "method": "scikit-image Laplacian-of-Gaussian blob detection inside a centred dish "
                                          f"mask ({int(100 * float(args.get('dish_fraction') or 0.9))} % of the "
                                          "shorter side)",
            "notes": ["touching colonies may be counted as one and debris as colonies: check the overlay"]}


# --------------------------------------------------------------------------- #
# Electrophysiology
# --------------------------------------------------------------------------- #

def ephys(path: str, args: dict, outputs: str) -> dict:
    lower = path.lower()
    if lower.endswith(".abf"):
        try:
            import pyabf
        except ImportError as exc:
            raise Missing("pyabf", "pyabf is not installed in the agent environment") from exc
        import numpy as np

        abf = pyabf.ABF(path)
        sweeps = []
        for number in range(min(abf.sweepCount, 50)):
            abf.setSweep(number)
            y = np.asarray(abf.sweepY)
            sweeps.append({"sweep": number, "min": float(y.min()), "max": float(y.max()), "mean": float(y.mean())})
        files = []
        try:
            import matplotlib

            matplotlib.use("Agg")
            import matplotlib.pyplot as plt

            figure = plt.figure(figsize=(9, 4))
            for number in range(min(abf.sweepCount, 10)):
                abf.setSweep(number)
                plt.plot(abf.sweepX, abf.sweepY, linewidth=0.7)
            plt.xlabel(abf.sweepLabelX)
            plt.ylabel(abf.sweepLabelY)
            target = free_path(outputs, stem_of(path) + "_sweeps", ".png")
            figure.savefig(target, dpi=120, bbox_inches="tight")
            files.append(target)
        except ImportError:
            pass
        return {"result": {"format": f"ABF {abf.abfVersionString}", "protocol": abf.protocol,
                           "sweeps": abf.sweepCount, "channels": abf.channelCount, "sample_rate_hz": abf.dataRate,
                           "sweep_length_s": abf.sweepLengthSec, "units": abf.adcUnits, "channel_names": abf.adcNames,
                           "per_sweep": sweeps}, "files": files, "method": "pyabf"}
    if lower.endswith(".nwb"):
        try:
            from pynwb import NWBHDF5IO
        except ImportError as exc:
            raise Missing("pynwb", "pynwb is not installed in the agent environment") from exc
        with NWBHDF5IO(path, "r", load_namespaces=True) as io:
            nwb = io.read()
            acquisition = {name: type(obj).__name__ for name, obj in nwb.acquisition.items()}
            processing = {name: sorted(module.data_interfaces) for name, module in nwb.processing.items()}
            result = {"format": "NWB", "session_description": nwb.session_description,
                      "session_start": str(nwb.session_start_time), "acquisition": acquisition,
                      "processing": processing, "devices": sorted(nwb.devices),
                      "electrodes": int(len(nwb.electrodes)) if nwb.electrodes is not None else 0,
                      "units": int(len(nwb.units)) if nwb.units is not None else 0,
                      "subject_species": getattr(nwb.subject, "species", None) if nwb.subject else None}
        return {"result": result, "files": [], "method": "pynwb",
                "notes": ["subject identifiers are not reported (personal data)"]}
    raise ValueError("ephys reads .abf and .nwb files")


# --------------------------------------------------------------------------- #
# Species identification (local models only)
# --------------------------------------------------------------------------- #

def birdsong(path: str, args: dict, outputs: str) -> dict:
    try:
        from birdnetlib import Recording
        from birdnetlib.analyzer import Analyzer
    except ImportError as exc:
        raise Missing("birdnetlib", "BirdNET (birdnetlib) is not installed in the agent environment") from exc
    options = {"min_conf": float(args.get("min_confidence") or 0.25)}
    for key in ("lat", "lon"):
        if args.get(key) not in (None, ""):
            options[key] = float(args[key])
    if args.get("date"):
        import datetime as dt

        options["date"] = dt.date.fromisoformat(str(args["date"])[:10])
    recording = Recording(Analyzer(), path, **options)
    recording.analyze()
    detections = [{"common_name": d.get("common_name"), "scientific_name": d.get("scientific_name"),
                   "start_s": d.get("start_time"), "end_s": d.get("end_time"), "confidence": round(d.get("confidence", 0), 3)}
                  for d in recording.detections]
    table = free_path(outputs, stem_of(path) + "_birdnet", ".csv")
    with open(table, "x", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["common_name", "scientific_name", "start_s", "end_s", "confidence"])
        writer.writeheader()
        writer.writerows(detections)
    return {"result": {"detections": detections[:200], "count": len(detections)}, "files": [table],
            "method": "BirdNET (birdnetlib, local model)"}


def identify_photo(path: str, args: dict, outputs: str) -> dict:
    try:
        from bioclip import Rank, TreeOfLifeClassifier
    except ImportError as exc:
        raise Missing("bioclip", "BioCLIP (pybioclip) is not installed in the agent environment") from exc
    rank = getattr(Rank, str(args.get("rank") or "species").upper(), Rank.SPECIES)
    try:
        classifier = TreeOfLifeClassifier()
    except Exception as exc:                  # the model is not on this computer (offline sandbox: no download)
        raise Missing("bioclip_model", f"the BioCLIP model is not on this computer ({str(exc)[:160]})") from exc
    predictions = classifier.predict(path, rank, k=int(args.get("top") or 5))
    return {"result": {"predictions": predictions}, "files": [], "method": "BioCLIP (pybioclip, local model)"}


OPERATIONS = {"image_info": image_info, "count_cells": count_cells, "count_colonies": count_colonies,
              "ephys": ephys, "birdsong": birdsong, "identify_photo": identify_photo}


def main() -> None:
    try:
        request = json.loads(sys.argv[1])
    except (IndexError, ValueError):
        reply({"ok": False, "error": "usage: biology_engine.py '<json request>'"})
        return
    operation = OPERATIONS.get(request.get("operation"))
    if operation is None:
        reply({"ok": False, "error": f"unknown operation {request.get('operation')!r}"})
        return
    try:
        answer = operation(request["path"], request.get("args") or {}, request["outputs"])
        reply({"ok": True, **answer})
    except Missing as exc:
        reply({"ok": False, "missing": exc.args[0], "error": exc.args[1]})
    except ImportError as exc:
        reply({"ok": False, "missing": getattr(exc, "name", "") or "", "error": f"missing library: {exc}"})
    except Exception as exc:                  # reported to the model as the failure text
        reply({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


if __name__ == "__main__":
    main()
