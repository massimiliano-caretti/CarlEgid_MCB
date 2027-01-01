"""
Colour, computed:

  LUTs          3D LUTs read and written: Resolve / Adobe .cube (LUT_3D_SIZE, DOMAIN_MIN / MAX, red changing
                fastest, floats) and Autodesk / Lustre .3dl (an input mesh line, integer outputs of 10 / 12 / 16 bits,
                blue changing fastest); conversion between them; a LUT applied to a colour (trilinear) to check it
  frame stats   per-channel mean / spread / percentiles, Rec.709 luma, clipped shadows and highlights of a still
                (frames are extracted by ffmpeg in the tool)
  shot matching a LUT that moves one shot's colour statistics onto a reference shot (per-channel mean and spread
                transfer, the Reinhard method in RGB), with the gains it applies
  correction    a LUT for a basic grade: exposure in stops, contrast around mid-grey, saturation, white balance
                (warm / cool, tint)
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from engine.domains.arts.film import FilmError
from engine.formats.common.budget import check_size

MAX_LUT_SIZE = 129
MAX_LUT_BYTES = 64 * 1024 * 1024
LUMA_709 = np.array([0.2126, 0.7152, 0.0722])


def identity(size: int = 33) -> np.ndarray:
    """(size**3, 3) table, red changing fastest (the .cube order)."""
    axis = np.linspace(0.0, 1.0, size)
    b, g, r = np.meshgrid(axis, axis, axis, indexing="ij")
    return np.stack([r.ravel(), g.ravel(), b.ravel()], axis=1)


def read_cube(text: str) -> dict:
    size, title = 0, ""
    domain_min, domain_max = [0.0, 0.0, 0.0], [1.0, 1.0, 1.0]
    rows = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        upper = line.upper()
        if upper.startswith("TITLE"):
            title = line[5:].strip().strip('"')
        elif upper.startswith("LUT_3D_SIZE"):
            size = int(line.split()[1])
        elif upper.startswith("LUT_1D_SIZE"):
            raise FilmError("1D LUTs are not supported: give a 3D LUT (LUT_3D_SIZE)")
        elif upper.startswith("DOMAIN_MIN"):
            domain_min = [float(v) for v in line.split()[1:4]]
        elif upper.startswith("DOMAIN_MAX"):
            domain_max = [float(v) for v in line.split()[1:4]]
        elif upper.startswith("LUT_3D_INPUT_RANGE"):
            low, high = (float(v) for v in line.split()[1:3])
            domain_min, domain_max = [low] * 3, [high] * 3
        elif re.match(r"^[-+.\deE]", line):
            rows.append([float(v) for v in line.split()[:3]])
    if not 2 <= size <= MAX_LUT_SIZE:
        raise FilmError("LUT_3D_SIZE missing or out of range (2-129)")
    if len(rows) != size ** 3:
        raise FilmError(f"the .cube has {len(rows)} entries, {size ** 3} expected for size {size}")
    return {"title": title, "size": size, "domain_min": domain_min, "domain_max": domain_max,
            "table": np.asarray(rows, dtype=np.float64)}


def write_cube(table: np.ndarray, size: int, title: str = "CarlEgid") -> str:
    lines = [f'TITLE "{title}"', f"LUT_3D_SIZE {size}", "DOMAIN_MIN 0.0 0.0 0.0", "DOMAIN_MAX 1.0 1.0 1.0"]
    lines += [f"{r:.6f} {g:.6f} {b:.6f}" for r, g, b in np.clip(table, 0.0, 1.0)]
    return "\n".join(lines) + "\n"


def read_3dl(text: str) -> dict:
    rows, mesh = [], []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or not re.match(r"^\d", line):
            continue
        values = [int(v) for v in line.split()]
        if len(values) > 3 and not mesh:
            mesh = values
        elif len(values) == 3:
            rows.append(values)
    size = round(len(rows) ** (1 / 3))
    if size < 2 or size ** 3 != len(rows):
        raise FilmError(f"the .3dl has {len(rows)} entries: not a cube of a whole size")
    top = max(max(r) for r in rows)
    depth = next(d for d in (1023, 4095, 65535) if top <= d)
    data = np.asarray(rows, dtype=np.float64) / depth
    # .3dl: blue fastest -> reorder to red fastest
    table = data.reshape(size, size, size, 3).transpose(2, 1, 0, 3).reshape(-1, 3)
    return {"title": "", "size": size, "domain_min": [0.0] * 3, "domain_max": [1.0] * 3, "table": table,
            "bit_depth": {1023: 10, 4095: 12, 65535: 16}[depth]}


def write_3dl(table: np.ndarray, size: int, bits: int = 12) -> str:
    depth = (1 << int(bits)) - 1
    mesh = np.round(np.linspace(0, 1023, size)).astype(int)
    lines = [" ".join(str(v) for v in mesh)]
    reordered = np.asarray(table).reshape(size, size, size, 3).transpose(2, 1, 0, 3).reshape(-1, 3)
    lines += [" ".join(str(int(v)) for v in row) for row in np.round(np.clip(reordered, 0, 1) * depth)]
    return "\n".join(lines) + "\n"


def load_lut(path: Path) -> dict:
    if not path.is_file():
        raise FilmError(f"{path} does not exist")
    check_size(path, MAX_LUT_BYTES, FilmError, "the LUT is larger than 64 MB")
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() == ".3dl":
        return read_3dl(text)
    if path.suffix.lower() == ".cube":
        return read_cube(text)
    raise FilmError("LUT format not supported: .cube or .3dl")


def apply_lut(lut: dict, rgb) -> list[float]:
    """One colour (0-1) through the LUT, trilinear interpolation (to check what a LUT does)."""
    size = lut["size"]
    low, high = np.asarray(lut["domain_min"]), np.asarray(lut["domain_max"])
    cube = lut["table"].reshape(size, size, size, 3)              # [b][g][r]
    position = np.clip((np.asarray(rgb, dtype=float) - low) / (high - low), 0, 1) * (size - 1)
    base = np.minimum(np.floor(position).astype(int), size - 2)
    frac = position - base
    out = np.zeros(3)
    for dr in (0, 1):
        for dg in (0, 1):
            for db in (0, 1):
                weight = (frac[0] if dr else 1 - frac[0]) * (frac[1] if dg else 1 - frac[1]) * \
                         (frac[2] if db else 1 - frac[2])
                out += weight * cube[base[2] + db, base[1] + dg, base[0] + dr]
    return [round(float(v), 6) for v in out]


def frame_stats(path: Path) -> dict:
    from PIL import Image

    with Image.open(path) as image:
        image.thumbnail((960, 960))
        pixels = np.asarray(image.convert("RGB"), dtype=np.float64) / 255.0
    flat = pixels.reshape(-1, 3)
    luma = flat @ LUMA_709
    return {
        "mean_rgb": [round(float(v), 4) for v in flat.mean(axis=0)],
        "std_rgb": [round(float(v), 4) for v in flat.std(axis=0)],
        "p05_rgb": [round(float(v), 4) for v in np.percentile(flat, 5, axis=0)],
        "p95_rgb": [round(float(v), 4) for v in np.percentile(flat, 95, axis=0)],
        "luma_mean": round(float(luma.mean()), 4), "luma_median": round(float(np.median(luma)), 4),
        "clipped_highlights_pct": round(float((flat.max(axis=1) >= 0.995).mean() * 100), 2),
        "crushed_shadows_pct": round(float((flat.max(axis=1) <= 0.01).mean() * 100), 2),
        "cast": _cast(flat.mean(axis=0)),
    }


def _cast(mean: np.ndarray) -> str:
    grey = float(mean.mean())
    if grey <= 0:
        return "black"
    deviation = (mean - grey) / grey
    if np.abs(deviation).max() < 0.04:
        return "neutral"
    names = ("red", "green", "blue")
    strongest = int(np.argmax(np.abs(deviation)))
    direction = "towards" if deviation[strongest] > 0 else "away from"
    return f"{direction} {names[strongest]} ({deviation[strongest] * 100:+.0f}%)"


def match_lut(source: dict, reference: dict, size: int = 33) -> tuple[np.ndarray, dict]:
    """LUT moving the source frame's per-channel mean / spread onto the reference's."""
    mean_s, std_s = np.asarray(source["mean_rgb"]), np.maximum(np.asarray(source["std_rgb"]), 1e-3)
    mean_r, std_r = np.asarray(reference["mean_rgb"]), np.asarray(reference["std_rgb"])
    gain = np.clip(std_r / std_s, 0.25, 4.0)
    table = identity(size)
    table = (table - mean_s) * gain + mean_r
    return np.clip(table, 0.0, 1.0), {"gain_rgb": [round(float(v), 4) for v in gain],
                                      "offset_rgb": [round(float(v), 4) for v in mean_r - mean_s * gain],
                                      "method": "per-channel mean and standard deviation transfer (Reinhard, RGB)"}


def correction_lut(exposure_stops: float = 0.0, contrast: float = 1.0, saturation: float = 1.0,
                   warmth: float = 0.0, tint: float = 0.0, size: int = 33) -> np.ndarray:
    """Basic grade: exposure (stops, linear-light gain), contrast around 0.18 grey (display), saturation (Rec.709
    luma kept), warmth (-1 cool .. +1 warm: red up / blue down), tint (-1 green .. +1 magenta)."""
    for name, value, low, high in (("exposure_stops", exposure_stops, -4, 4), ("contrast", contrast, 0.2, 3),
                                   ("saturation", saturation, 0, 3), ("warmth", warmth, -1, 1), ("tint", tint, -1, 1)):
        if not low <= float(value) <= high:
            raise FilmError(f"{name} must be between {low} and {high}")
    table = identity(size)
    linear = np.power(table, 2.4) * (2.0 ** float(exposure_stops))       # display -> approximately linear light
    table = np.power(np.clip(linear, 0, 1), 1 / 2.4)
    pivot = 0.18 ** (1 / 2.4)
    table = (table - pivot) * float(contrast) + pivot
    luma = (table @ LUMA_709)[:, None]
    table = luma + (table - luma) * float(saturation)
    table = table * np.array([1 + 0.1 * warmth, 1 - 0.1 * tint * 0.5, 1 - 0.1 * warmth]) + \
        np.array([0.0, -0.02 * tint, 0.0])
    return np.clip(table, 0.0, 1.0)
