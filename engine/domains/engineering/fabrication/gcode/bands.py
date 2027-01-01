"""Bands of calibration towers: values per band inserted at the layer heights."""

from __future__ import annotations

from engine.domains.engineering.fabrication import FabricationError

from engine.domains.engineering.fabrication.gcode.model import _strip, _words


# --------------------------------------------------------------------------- #
# Bands (calibration towers)
# --------------------------------------------------------------------------- #

def band_values(start: float, step: float, count: int) -> list[float]:
    if count < 1 or count > 100:
        raise FabricationError("a tower has 1 to 100 bands")
    return [round(start + step * i, 6) for i in range(count)]


def insert_bands(lines: list[str], first_z: float, band_height: float, values: list[float], template: str
                 ) -> tuple[list[str], list[dict]]:
    """
    The lines with `template` (with {value}, e.g. "M104 S{value}") inserted before the first extruding move at a Z
    at or above each band's start (first_z + k * band_height). Returns (new lines, where each band starts).
    """
    if band_height <= 0:
        raise FabricationError("band_height must be positive")
    if "{value}" not in template:
        raise FabricationError("the command template needs {value}, e.g. 'M104 S{value}'")
    starts = [first_z + band_height * k for k in range(len(values))]
    output, placed = [], []
    index, z, absolute, scale, e_relative, e = 0, 0.0, True, 1.0, False, 0.0
    for number, line in enumerate(lines):
        code, _ = _strip(line)
        g_codes, m_codes, words = _words(code)
        for g in g_codes:
            scale = 25.4 if g == 20 else 1.0 if g == 21 else scale
            absolute = True if g == 90 else False if g == 91 else absolute
        e_relative = True if 83 in m_codes else False if 82 in m_codes else e_relative
        if 92 in g_codes and "E" in words:
            e = words["E"]
        moves = any(g in (0, 1) for g in g_codes)
        if "Z" in words and moves:
            z = words["Z"] * scale if absolute else z + words["Z"] * scale
        if moves and "E" in words and ("X" in words or "Y" in words):
            # a band starts at the first EXTRUDING move at its height: a Z-hop never starts one (review 2026-10-29)
            extruded = words["E"] if e_relative or not absolute else words["E"] - e
            e = e if e_relative or not absolute else words["E"]
            while extruded > 0 and index < len(values) and z >= starts[index] - 1e-9:
                output.append(template.format(value=_fmt(values[index])) + f" ; CarlEgid band {index + 1}\n")
                placed.append({"band": index + 1, "value": values[index], "from_z_mm": round(z, 3), "line": number + 1})
                index += 1
        output.append(line if line.endswith("\n") else line + "\n")
    if index < len(values):
        raise FabricationError(f"only {index} of {len(values)} bands fit: the print ends at Z {z:.2f} mm (lower "
                               "first_z / band_height or fewer bands)")
    return output, placed


def _fmt(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") if value != int(value) else str(int(value))
