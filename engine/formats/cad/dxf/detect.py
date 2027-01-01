"""DXF / DWG detection, the limits, versions, units and colours."""

from __future__ import annotations

from pathlib import Path



MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_PAIRS = 12_000_000
MAX_INSERT_DEPTH = 8
MAX_COPIES = 200_000                 # shapes produced by block references and arrays
MAX_SHAPES = 400_000
BINARY_SENTINEL = b"AutoCAD Binary DXF"

ACAD_VERSIONS = {"AC1009": "R12", "AC1012": "R13", "AC1014": "R14", "AC1015": "R2000", "AC1018": "2004",
                 "AC1021": "2007", "AC1024": "2010", "AC1027": "2013", "AC1032": "2018"}
DWG_VERSIONS = dict(ACAD_VERSIONS, **{"AC1.40": "1.40", "AC2.10": "2.10", "AC1001": "2.2", "AC1002": "2.5",
                                      "AC1003": "2.6", "AC1004": "R9", "AC1006": "R10"})
INSUNITS = {0: "unitless", 1: "inches", 2: "feet", 3: "miles", 4: "millimetres", 5: "centimetres", 6: "metres",
            7: "kilometres", 8: "microinches", 9: "mils", 10: "yards", 11: "ångströms", 12: "nanometres",
            13: "microns", 14: "decimetres", 15: "decametres", 16: "hectometres", 17: "gigametres",
            18: "astronomical units", 19: "light years", 20: "parsecs", 21: "US survey feet"}
UNIT_TO_MM = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0, 7: 1e6, 8: 25.4e-6, 9: 0.0254, 10: 914.4, 13: 0.001,
              14: 100.0, 21: 304.8006096}
UNIT_NAMES = {"mm": 4, "millimetres": 4, "millimeters": 4, "cm": 5, "m": 6, "in": 1, "inch": 1, "inches": 1,
              "ft": 2, "feet": 2, "unitless": 0, "um": 13, "microns": 13}
# AutoCAD Color Index: the first nine, the rest drawn grey
ACI = {1: "#e03131", 2: "#f2c94c", 3: "#2f9e44", 4: "#15aabf", 5: "#1c7ed6", 6: "#ae3ec9", 7: "#212529",
       8: "#868e96", 9: "#ced4da"}
CONTOUR_TYPES = {"LINE", "ARC", "CIRCLE", "LWPOLYLINE", "POLYLINE", "SPLINE", "ELLIPSE"}

DWG_NOT_SUPPORTED = ("DWG is not supported yet: it is a closed binary format and CarlEgid has no DWG reader. Export "
                     "it as DXF from the CAD program (Save As > DXF, any version; R2000 or R12 for laser/CNC), then "
                     "CarlEgid reads the DXF.")


class DxfError(ValueError):
    """Not a readable DXF file (the message says why)."""


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

def _head(path: Path, size: int = 2048) -> bytes:
    try:
        with open(path, "rb") as handle:
            return handle.read(size)
    except OSError:
        return b""


def detect(path: Path) -> str | None:
    """'dxf', 'dxf_binary', 'dwg' or None."""
    suffix = Path(path).suffix.lower()
    if suffix == ".dwg":
        return "dwg"
    if suffix == ".dxf":
        head = _head(path)
        if head.startswith(BINARY_SENTINEL):
            return "dxf_binary"
        return "dxf"
    return None


def is_dxf_file(path: Path) -> bool:
    return detect(Path(path)) is not None


def dwg_version(path: Path) -> str:
    """The AutoCAD release a DWG was saved with (its first six bytes), or 'unknown'."""
    code = _head(path, 6).decode("latin-1", errors="replace")
    return f"AutoCAD {DWG_VERSIONS[code]} ({code})" if code in DWG_VERSIONS else f"unknown version ({code!r})"


def describe_dwg(path: Path) -> str:
    size = path.stat().st_size
    return f"DWG drawing {path.name}: {dwg_version(path)}, {size:,} bytes.\n{DWG_NOT_SUPPORTED}"
