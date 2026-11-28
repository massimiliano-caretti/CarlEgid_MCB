"""Shared by the 3D readers: limits, suffixes, MeshError, size / XML / triangle checks, sibling files, colours."""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from engine.formats.mesh3d.mesh import MAX_TRIANGLES


MAX_FILE_BYTES = 512 * 1024 * 1024
MESH_SUFFIXES = {".stl", ".obj", ".ply", ".off", ".3mf", ".gltf", ".glb"}
INFO_SUFFIXES = {".gcode", ".gco", ".g", ".bgcode", ".blend", ".step", ".stp", ".iges", ".igs", ".fbx", ".dae"}
THREE_D_SUFFIXES = MESH_SUFFIXES | INFO_SUFFIXES
MAX_GCODE_LINES = 30_000_000
MAX_GLTF_PARTS = 10_000                  # mesh instances placed by the glTF node tree or the 3MF components
UNIT_NAMES = {"micron": "um", "millimeter": "mm", "centimeter": "cm", "meter": "m", "inch": "in", "foot": "ft"}


class MeshError(ValueError):
    """The file cannot be read as a 3D model (the text says why)."""


def is_3d_file(path: Path) -> bool:
    return path.suffix.lower() in THREE_D_SUFFIXES and not (path.suffix.lower() == ".g" and not _looks_like_gcode(path))


def _looks_like_gcode(path: Path) -> bool:
    try:
        head = path.open("rb").read(4096).decode("ascii", "replace")
    except OSError:
        return False
    return bool(re.search(r"^\s*(G[0-9]+|M[0-9]+|;)", head, re.MULTILINE))


def _check_size(path: Path) -> None:
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise MeshError(f"file too large to read ({size:,} bytes, limit {MAX_FILE_BYTES:,})")


def _safe_xml(data: bytes):
    """Untrusted XML through format_safety (entity declarations refused in any encoding, UTF-16 included)."""
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        return safe_xml(data)
    except UnsafeDocument as exc:
        raise MeshError(f"XML with a DOCTYPE or entities refused ({exc})") from exc
    except ElementTree.ParseError as exc:
        raise MeshError(f"invalid XML: {exc}") from exc


def _check_triangles(count: int) -> None:
    if count > MAX_TRIANGLES:
        raise MeshError(f"more than {MAX_TRIANGLES:,} triangles: too large to read here")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _sibling(path: Path, reference: str) -> Path | None:
    """A file referenced by another (glTF buffer, .mtl): only a plain name in the same folder."""
    name = reference.replace("\\", "/")
    if not name or name.startswith("/") or ".." in PurePosixPath(name).parts or re.match(r"^[A-Za-z]:", name) or "://" in name:
        return None
    candidate = (path.parent / name).resolve()
    if not candidate.is_relative_to(path.parent.resolve()) or not candidate.is_file():
        return None
    return candidate


def parse_color(value) -> tuple[float, float, float, float] | None:
    """#RGB, #RRGGBB, #RRGGBBAA or a list of 3-4 numbers (0-1, or 0-255 when any is above 1)."""
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip().lstrip("#")
        if len(text) == 3:
            text = "".join(c * 2 for c in text)
        if re.fullmatch(r"[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", text):
            numbers = [int(text[i:i + 2], 16) / 255 for i in range(0, len(text), 2)]
            return tuple(numbers + [1.0] * (4 - len(numbers)))
        return None
    try:
        numbers = [float(v) for v in value][:4]
    except (TypeError, ValueError):
        return None
    if len(numbers) < 3:
        return None
    if any(v > 1 for v in numbers[:3]):
        numbers = [v / 255 for v in numbers[:3]] + numbers[3:]
    numbers += [1.0] * (4 - len(numbers))
    return tuple(min(1.0, max(0.0, v)) for v in numbers)
