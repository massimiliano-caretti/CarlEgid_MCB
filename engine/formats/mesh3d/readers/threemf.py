"""3MF: the zip package, objects, components, colours and build transforms."""

from __future__ import annotations

import zipfile
from pathlib import Path

import numpy as np

from engine.formats.mesh3d.mesh import Model, as_part

from engine.formats.mesh3d.readers.common import (
    MAX_FILE_BYTES,
    MeshError,
    UNIT_NAMES,
    _check_triangles,
    _local,
    _safe_xml,
    parse_color,
)
from engine.formats.mesh3d.readers import common as _common_module   # patched names: read at call time


# --------------------------------------------------------------------------- #
# 3MF
# --------------------------------------------------------------------------- #

IDENTITY_3X4 = np.array([[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]], dtype=np.float64)


def _transform_3mf(text: str | None) -> np.ndarray:
    """3MF transform "m00 m01 m02 m10 m11 m12 m20 m21 m22 m30 m31 m32" (row vectors) as a 4x4 column matrix."""
    matrix = np.eye(4)
    if not text:
        return matrix
    values = [float(v) for v in text.split()]
    if len(values) != 12:
        return matrix
    m = np.array(values).reshape(4, 3)
    matrix[:3, :3] = m[:3].T
    matrix[:3, 3] = m[3]
    return matrix


def _apply(matrix: np.ndarray, vertices: np.ndarray) -> np.ndarray:
    return vertices @ matrix[:3, :3].T + matrix[:3, 3]


def read_3mf(path: Path) -> Model:
    from engine.formats.common.safety import SafeZip, UnsafeDocument

    try:
        archive = SafeZip(path, MAX_FILE_BYTES)      # the safe extractor's listing checks, byte caps per member
    except zipfile.BadZipFile as exc:
        raise MeshError("not a 3MF file (not a zip)") from exc
    except UnsafeDocument as exc:
        raise MeshError(f"3MF refused: {exc}") from exc
    with archive:
        names = archive.namelist()
        model_name = None
        if "_rels/.rels" in names:
            rels = _safe_xml(archive.read("_rels/.rels", 1024 * 1024))
            for rel in rels:
                if "3dmodel" in rel.get("Type", "") and rel.get("Target"):
                    model_name = rel.get("Target").lstrip("/")
        if not model_name or model_name not in names:
            model_name = next((n for n in names if n.lower().endswith(".model")), None)
        if not model_name:
            raise MeshError("3MF without a model part")
        try:
            root = _safe_xml(archive.read(model_name))
        except UnsafeDocument as exc:
            raise MeshError(f"3MF model part refused: {exc}") from exc
        thumbnails = [n for n in names if n.lower().endswith((".png", ".jpg", ".jpeg")) and "thumbnail" in n.lower()]
    unit = root.get("unit", "millimeter")
    model = Model(source_format="3MF", up_axis="Z", units=UNIT_NAMES.get(unit, unit))
    metadata = {m.get("name"): (m.text or "").strip() for m in root.iter() if _local(m.tag) == "metadata" and m.get("name")}
    if metadata:
        model.info["metadata"] = {k: v for k, v in metadata.items() if v}
    if thumbnails:
        model.info["thumbnail"] = thumbnails[0]
    colours: dict[str, list] = {}
    objects: dict[str, object] = {}
    for element in root.iter():
        tag = _local(element.tag)
        if tag == "basematerials":
            colours[element.get("id")] = [parse_color(b.get("displaycolor")) for b in element if _local(b.tag) == "base"]
        elif tag == "colorgroup":
            colours[element.get("id")] = [parse_color(c.get("color")) for c in element if _local(c.tag) == "color"]
        elif tag == "object":
            objects[element.get("id")] = element

    budget = [0, 0]                           # triangles placed so far, objects visited

    def object_parts(object_id: str, matrix: np.ndarray, depth: int = 0) -> None:
        budget[1] += 1                        # components of empty objects fan out too
        if budget[1] > 10 * _common_module.MAX_GLTF_PARTS:
            raise MeshError("the 3MF components repeat objects too many times")
        element = objects.get(object_id)
        if element is None or depth > 16:
            return
        name = element.get("name") or f"object {object_id}"
        for child in element:
            kind = _local(child.tag)
            if kind == "mesh":
                vertices, triangles, colour = [], [], None
                for section in child:
                    if _local(section.tag) == "vertices":
                        vertices = [(float(v.get("x", 0)), float(v.get("y", 0)), float(v.get("z", 0))) for v in section]
                    elif _local(section.tag) == "triangles":
                        triangles = [(int(t.get("v1", 0)), int(t.get("v2", 0)), int(t.get("v3", 0))) for t in section]
                pid, pindex = element.get("pid"), element.get("pindex")
                if pid in colours and colours[pid]:
                    index = int(pindex or 0)
                    colour = colours[pid][index] if index < len(colours[pid]) else None
                # components repeat objects: a few hundred bytes fanned out to 100 000 parts (review 2026-10-29)
                budget[0] += len(triangles)
                _check_triangles(budget[0])
                if len(model.parts) >= _common_module.MAX_GLTF_PARTS:
                    raise MeshError(f"more than {_common_module.MAX_GLTF_PARTS:,} mesh instances placed by the components")
                array = _apply(matrix, np.array(vertices, dtype=np.float64).reshape(-1, 3))
                model.parts.append(as_part(name, array, triangles, colour))
            elif kind == "components":
                for component in child:
                    if _local(component.tag) != "component":
                        continue
                    if any(_local(key) == "path" for key in component.attrib):
                        model.notes.append("component in another model part (production extension) not read")
                        continue
                    object_parts(component.get("objectid"), matrix @ _transform_3mf(component.get("transform")), depth + 1)

    build = [item for item in root.iter() if _local(item.tag) == "item"]
    if build:
        for item in build:
            object_parts(item.get("objectid"), _transform_3mf(item.get("transform")))
    else:
        for object_id in objects:
            object_parts(object_id, np.eye(4))
    if not model.parts:
        raise MeshError("3MF without meshes")
    return model
