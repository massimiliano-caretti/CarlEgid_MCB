"""One entry point per 3D file: the reader of each suffix, the description of any 3D file."""

from __future__ import annotations

import struct
import zipfile
from pathlib import Path

from engine.formats.mesh3d.mesh import Model, fmt_number, stats_text

# glTF / GLB: engine/formats/mesh3d/gltf.py
from engine.formats.mesh3d.gltf import read_gltf

from engine.formats.mesh3d.readers.common import MESH_SUFFIXES, MeshError, _check_size
from engine.formats.mesh3d.readers.meshes import read_obj, read_off, read_ply, read_stl
from engine.formats.mesh3d.readers.threemf import read_3mf


# --------------------------------------------------------------------------- #
# Dispatch
# --------------------------------------------------------------------------- #

READERS = {".stl": read_stl, ".obj": read_obj, ".ply": read_ply, ".off": read_off, ".3mf": read_3mf,
           ".gltf": read_gltf, ".glb": read_gltf}


def read_model(path: Path) -> Model:
    """The meshes of a mesh file (MeshError when it cannot be read)."""
    path = Path(path)
    reader = READERS.get(path.suffix.lower())
    if reader is None:
        raise MeshError(f"{path.suffix} files carry no mesh that can be read here")
    _check_size(path)
    try:
        return reader(path)
    except MeshError:
        raise
    except (ValueError, KeyError, IndexError, TypeError, struct.error, OSError, zipfile.BadZipFile) as exc:
        raise MeshError(f"cannot read the {path.suffix[1:].upper()} file: {type(exc).__name__}: {exc}") from exc


def describe_3d_file(path: Path) -> str:
    """Readable description of any supported 3D file (mesh statistics or header-level information)."""
    from engine.formats.mesh3d import formats_info

    path = Path(path)
    suffix = path.suffix.lower()
    header = f"3D FILE: {path.name} ({path.stat().st_size:,} bytes)"
    if suffix in MESH_SUFFIXES:
        model = read_model(path)
        lines = [header, f"Format: {model.source_format}" + (f" ({model.info['encoding']})" if model.info.get("encoding") else "")]
        if model.info.get("generator"):
            lines.append(f"Generator: {model.info['generator']}")
        if model.info.get("header"):
            lines.append(f"Header: {model.info['header'][:80]}")
        if model.info.get("metadata"):
            lines.append("Metadata: " + "; ".join(f"{k}: {v}" for k, v in list(model.info["metadata"].items())[:8]))
        if model.info.get("materials"):
            lines.append("Materials: " + ", ".join(map(str, model.info["materials"][:20])))
        lines.append(stats_text(model))
        lines += [f"Note: {note}" for note in dict.fromkeys(model.notes)]
        return "\n".join(lines)
    return header + "\n" + formats_info.describe(path)


def short_description(path: Path) -> str:
    """One or two lines for an attachment (format, parts, triangles, size, watertight)."""
    from engine.formats.mesh3d import formats_info
    from engine.formats.mesh3d.mesh import model_bounds, part_stats

    path = Path(path)
    if path.suffix.lower() not in MESH_SUFFIXES:
        return "; ".join(formats_info.describe(path).splitlines()[:4])[:400]
    model = read_model(path)
    stats = [part_stats(p) for p in model.parts]
    bounds = model_bounds(model)
    size = " x ".join(fmt_number(v) for v in (bounds[1] - bounds[0])) if bounds is not None else "?"
    closed = sum(1 for s in stats if s.watertight)
    return (f"3D model ({model.source_format}): {len(stats)} parts, {sum(s.triangles for s in stats):,} triangles, "
            f"size {size} {model.units or 'units'}, {closed} of {len(stats)} parts watertight")
