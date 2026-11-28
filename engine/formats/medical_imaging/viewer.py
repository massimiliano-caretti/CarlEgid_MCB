"""
Volumes of the slice viewer of the right panel (interface/js/components/medimage_view.js).

A medical result that opens the viewer stores its voxels here: data/cache/medimaging/<token>.npy (the canonical RAS
volume, or the frames of a 2-D image / cine) + <token>.json (the chat it belongs to, shape, spacing, modality, the
window of the file, the presets). The route (engine/api/routes/files/medical_imaging.py) draws one slice per request from the
memory-mapped array: a plane, an index, a window; only the owner of the chat gets it (the token alone is not enough).

The cache is bounded by medimaging.cache_mb: the oldest volumes are removed first. The files are owner-only (0600):
they hold health data.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import numpy as np

from engine.formats.medical_imaging import MedImagingError
from engine.formats.medical_imaging.render import apply_window, choose_window, png_bytes, presets_for, to_pil
from engine.formats.medical_imaging.volume import PLANES, Volume

TOKEN = re.compile(r"^[0-9a-f]{32}$")
VOLUME, FRAMES = "volume", "frames"


def cache_dir(settings) -> Path:
    """The cache of before (data/cache/medimaging): still read, no longer written when media_home is configured."""
    return Path(settings.paths.data_dir) / "cache" / "medimaging"


def store_dir(settings, conversation_id: str | None) -> Path:
    """Where a new view is cached: the media cache of the chat's person or of CarlEgid (media_places.py)."""
    from engine.storage import media_places

    return media_places.new(media_places.MEDIMAGING, cache_dir(settings), conversation_id)


def _cached(settings, name: str) -> Path:
    """A cached file by its name, in any home's cache or the one of before (the first place when none holds it)."""
    from engine.storage import media_places

    found = media_places.find(media_places.MEDIMAGING, cache_dir(settings), name)
    return (found or store_dir(settings, None)) / name


def _save_private(path: Path, writer) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        writer(handle)


def _compact(array: np.ndarray) -> np.ndarray:
    """int16 when the values are integers in its range (half the size of float32), else float32; colour stays uint8."""
    if array.dtype == np.uint8:
        return array
    if array.size and np.issubdtype(array.dtype, np.number):
        low, high = float(np.nanmin(array)), float(np.nanmax(array))
        if -32768 <= low and high <= 32767 and (np.issubdtype(array.dtype, np.integer)
                                               or np.array_equal(array, np.round(array))):
            return array.astype(np.int16)
    return array.astype(np.float32)


def store(settings, conversation_id: str, title: str, *, volume: Volume | None = None, frames: np.ndarray | None = None,
          pixel_mm: tuple[float, float] = (1.0, 1.0), modality: str = "", window: tuple[float, float] | None = None,
          invert: bool = False, frame_ms: float | None = None, cache_mb: int = 2048) -> dict:
    """Stores a volume (canonical) or frames; returns the viewer's preview fields (token, kind, counts)."""
    from engine.core.ids import new_id

    folder = store_dir(settings, conversation_id)
    folder.mkdir(parents=True, exist_ok=True)
    token = new_id()                          # 32 hexadecimal characters (TOKEN)
    if volume is not None:
        data = volume.data if volume.data.ndim == 3 else volume.data[..., 0]
        array = _compact(data)
        meta = {"kind": VOLUME, "shape": list(array.shape), "spacing": list(volume.spacing),
                "counts": {plane: volume.plane_count(plane) for plane in PLANES}, "modality": volume.modality,
                "units": volume.units, "window": list(volume.window) if volume.window else None,
                "invert": volume.photometric == "MONOCHROME1"}
        modality = volume.modality
    elif frames is not None:
        array = frames if frames.dtype == np.uint8 and frames.ndim == 4 else _compact(frames)
        meta = {"kind": FRAMES, "shape": list(array.shape), "pixel_mm": list(pixel_mm),
                "counts": {"frame": int(array.shape[0])}, "modality": modality, "units": "HU" if modality == "CT" else "",
                "window": list(window) if window else None, "invert": invert, "frame_ms": frame_ms,
                "colour": bool(array.ndim == 4)}
    else:
        raise MedImagingError("nothing to show")
    meta.update({"token": token, "conversation_id": conversation_id, "title": title[:200],
                 "presets": presets_for(modality)})
    _save_private(folder / f"{token}.npy", lambda handle: np.save(handle, array, allow_pickle=False))
    _save_private(folder / f"{token}.json", lambda handle: handle.write(json.dumps(meta).encode("utf-8")))
    _evict(folder, int(cache_mb) * 1024 * 1024, keep=token)
    return {key: meta.get(key) for key in ("token", "kind", "counts", "presets", "modality", "title", "frame_ms")}


def _evict(folder: Path, limit: int, keep: str) -> None:
    """The oldest cached volumes removed until the cache fits (another chat's store may be evicting too: a file
    already gone is skipped, never an error)."""
    sized = []
    for path in folder.glob("*.npy"):
        try:
            info = path.stat()
        except FileNotFoundError:
            continue
        sized.append((info.st_mtime, info.st_size, path))
    sized.sort(key=lambda item: item[0])
    total = sum(size for _, size, _ in sized)
    for _, size, path in sized:
        if total <= limit or path.stem == keep:
            continue
        total -= size
        path.unlink(missing_ok=True)
        path.with_suffix(".json").unlink(missing_ok=True)


def load_meta(settings, token: str) -> dict | None:
    if not TOKEN.match(token or ""):
        return None
    path = _cached(settings, f"{token}.json")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def public_meta(meta: dict) -> dict:
    """What the page needs (never the chat id)."""
    return {key: meta.get(key) for key in ("token", "kind", "shape", "spacing", "pixel_mm", "counts", "modality",
                                           "units", "window", "presets", "title", "frame_ms", "colour")}


def render_slice(settings, meta: dict, plane: str, index: int | None, preset: str | None, center: float | None,
                 width: float | None, max_px: int = 768) -> tuple[bytes, dict]:
    """(PNG bytes, the window used) of one slice / frame."""
    path = _cached(settings, f"{meta['token']}.npy")
    try:
        array = np.load(path, mmap_mode="r", allow_pickle=False)
    except (OSError, ValueError) as exc:
        raise MedImagingError("this view is no longer cached: inspect the file again") from exc
    if meta["kind"] == VOLUME:
        plane = plane if plane in PLANES else "axial"
        volume = Volume(array, _affine(meta["spacing"]), meta.get("modality", ""), window=tuple(meta["window"]) if meta.get("window") else None)
        image, row_mm, col_mm = volume.plane(plane, index)
    else:
        count = int(array.shape[0])
        frame = count // 2 if index is None else min(max(int(index), 0), count - 1)
        image = np.asarray(array[frame])
        row_mm, col_mm = meta.get("pixel_mm") or (1.0, 1.0)
    image = np.asarray(image)
    window = choose_window(image, meta.get("modality", ""), tuple(meta["window"]) if meta.get("window") else None,
                           preset, center, width)
    pixels = apply_window(image, window, bool(meta.get("invert")))
    picture = to_pil(pixels, row_mm, col_mm, max_px)
    return png_bytes(picture), {"center": window.center, "width": window.width, "source": window.source}


def _affine(spacing: list[float]) -> np.ndarray:
    affine = np.eye(4)
    affine[0, 0], affine[1, 1], affine[2, 2] = spacing
    return affine
