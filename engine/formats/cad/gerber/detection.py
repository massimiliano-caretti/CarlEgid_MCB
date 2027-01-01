"""
Gerber / Excellon detection: the limits, the suffixes, the content sniffing and the layer function named by a file
name.
"""

from __future__ import annotations

import re
from pathlib import Path



MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_COMMANDS = 6_000_000
DRILL_NUMBER = r"[+-]?(?:\d+\.?\d*|\.\d+)"     # one decimal point at most: float() never fails on it

GERBER_SUFFIXES = {".gbr", ".ger", ".gtl", ".gbl", ".gto", ".gbo", ".gts", ".gbs", ".gtp", ".gbp", ".gko", ".gm1",
                   ".gml", ".gm", ".gmb", ".gpt", ".gpb", ".gg1", ".g1", ".g2", ".g3", ".g4", ".gl1", ".gl2", ".gl3",
                   ".gl4", ".pho", ".art", ".cmp", ".sol", ".stc", ".sts", ".plc", ".pls", ".gd1"}
DRILL_SUFFIXES = {".drl", ".xln", ".exc", ".drd", ".tap"}
SNIFFED_SUFFIXES = {".txt"}                  # drill files are often .txt: only with an Excellon header

# File name endings -> layer function, when the file has no %TF.FileFunction
NAME_FUNCTIONS = (((".gtl", "-f_cu", "_f_cu", "f.cu", ".cmp", "top_copper", "toplayer", "copper_top"), "Copper, top"),
    ((".gbl", "-b_cu", "_b_cu", "b.cu", ".sol", "bottom_copper", "bottomlayer", "copper_bottom"), "Copper, bottom"),
    ((".g1", ".g2", ".g3", ".g4", ".gl1", ".gl2", ".gl3", ".gl4", "-in1_cu", "-in2_cu", "_in1_cu", "_in2_cu"),
     "Copper, inner"),
    ((".gto", "-f_silkscreen", "-f_silks", "_f_silks", ".plc"), "Legend (silkscreen), top"),
    ((".gbo", "-b_silkscreen", "-b_silks", "_b_silks", ".pls"), "Legend (silkscreen), bottom"),
    ((".gts", "-f_mask", "_f_mask", ".stc"), "Solder mask, top"),
    ((".gbs", "-b_mask", "_b_mask", ".sts"), "Solder mask, bottom"),
    ((".gtp", "-f_paste", "_f_paste"), "Paste, top"), ((".gbp", "-b_paste", "_b_paste"), "Paste, bottom"),
    ((".gko", ".gm1", ".gml", ".gm", "-edge_cuts", "_edge_cuts", "outline", "profile"), "Profile (board outline)"))


class GerberError(ValueError):
    """Not a readable Gerber / Excellon file (the message says why)."""


def _head(path: Path, size: int = 4096) -> str:
    try:
        with open(path, "rb") as handle:
            return handle.read(size).decode("latin-1")
    except OSError:
        return ""


def _looks_like_excellon(head: str) -> bool:
    lines = [line.strip() for line in head.splitlines() if line.strip() and not line.strip().startswith(";")]
    return bool(lines) and (lines[0].upper().startswith("M48") or (lines[0] == "%" and len(lines) > 1
                                                                    and lines[1].upper().startswith("M48")))


def _looks_like_gerber(head: str) -> bool:
    return bool(re.search(r"%FS[LT]?[AI]?X\d\dY\d\d\*%|%MO(MM|IN)\*%|^G04 ", head, re.MULTILINE))


def detect(path: Path) -> str | None:
    """'gerber', 'drill' or None."""
    suffix = path.suffix.lower()
    if suffix in GERBER_SUFFIXES:
        head = _head(path)
        if _looks_like_excellon(head):                   # some tools write drill data as .gbr / .g1...
            return "drill"
        return "gerber" if _looks_like_gerber(head) or suffix in (".gbr", ".ger", ".gtl", ".gbl", ".gko") else None
    if suffix in DRILL_SUFFIXES:
        return "drill"
    if suffix in SNIFFED_SUFFIXES and _looks_like_excellon(_head(path)):
        return "drill"
    return None


def is_gerber_file(path: Path) -> bool:
    return detect(Path(path)) is not None


def _read(path: Path, max_bytes: int) -> str:
    size = path.stat().st_size
    if size > max_bytes:
        raise GerberError(f"{path.name} is {size / 1e6:.1f} MB: larger than the {max_bytes / 1e6:.0f} MB read limit")
    return path.read_bytes().decode("latin-1")


def function_from_name(name: str) -> str:
    lowered = name.lower()
    for endings, function in NAME_FUNCTIONS:
        if any(lowered.endswith(end) or end in lowered for end in endings):
            return function
    return ""
