"""glTF / GLB reader: .gltf (JSON + embedded data: URIs or .bin files next to it) and .glb (JSON + BIN chunks):
accessors of positions and indices, triangle primitives, node hierarchy with matrix / TRS, base colour of the
materials. Split from readers (whose package re-exports every name); the shared helpers come from readers.common."""

from __future__ import annotations

import base64
import json
import struct
from pathlib import Path

import numpy as np

from engine.formats.mesh3d.mesh import MAX_TRIANGLES, Model, as_part
from engine.formats.mesh3d.readers.common import (MAX_FILE_BYTES, MAX_GLTF_PARTS, MeshError, _check_triangles,
                                                  _sibling, parse_color)
from engine.formats.mesh3d.readers.threemf import _apply

# --------------------------------------------------------------------------- #
# glTF / GLB
# --------------------------------------------------------------------------- #

COMPONENT_TYPES = {5120: "i1", 5121: "u1", 5122: "i2", 5123: "u2", 5125: "u4", 5126: "f4"}
TYPE_SIZES = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def _gltf_buffers(path: Path, document: dict, binary_chunk: bytes | None) -> list[bytes]:
    buffers = []
    for index, buffer in enumerate(document.get("buffers", [])):
        uri = buffer.get("uri")
        if uri is None:
            buffers.append(binary_chunk or b"")
        elif uri.startswith("data:"):
            buffers.append(base64.b64decode(uri.split(",", 1)[1]))
        else:
            from urllib.parse import unquote

            source = _sibling(path, unquote(uri))
            if source is None:
                raise MeshError(f"buffer {uri} not found next to the file")
            if source.stat().st_size > MAX_FILE_BYTES:
                raise MeshError(f"buffer {uri} too large")
            buffers.append(source.read_bytes())
    return buffers


def _accessor(document: dict, buffers: list[bytes], index: int) -> np.ndarray:
    accessor = document["accessors"][index]
    if "sparse" in accessor:
        raise MeshError("sparse accessors are not supported")
    dtype = np.dtype("<" + COMPONENT_TYPES[accessor["componentType"]])
    width = TYPE_SIZES[accessor.get("type", "SCALAR")]
    count = int(accessor["count"])
    if not 0 <= count <= 3 * MAX_TRIANGLES:
        raise MeshError(f"accessor {index}: implausible count {count}")
    if "bufferView" not in accessor:          # all zeros: no allocation from a count alone (review 2026-10-29)
        raise MeshError(f"accessor {index} has no bufferView (zero-filled data is not supported)")
    view = document["bufferViews"][accessor["bufferView"]]
    data = buffers[view["buffer"]]
    start = int(view.get("byteOffset", 0)) + int(accessor.get("byteOffset", 0))
    stride = int(view.get("byteStride", 0) or dtype.itemsize * width)
    row = dtype.itemsize * width
    # every row inside the buffer: as_strided below reads memory without checking it (a hostile count or stride
    # would read beyond the buffer, into the process)
    if start < 0 or stride < row or (count and start + (count - 1) * stride + row > len(data)):
        raise MeshError(f"accessor {index} reaches beyond its buffer")
    if stride == dtype.itemsize * width:
        array = np.frombuffer(data, dtype=dtype, count=count * width, offset=start).reshape(count, width)
    else:
        rows = np.lib.stride_tricks.as_strided(np.frombuffer(data, dtype=np.uint8, offset=start),
                                               shape=(count, dtype.itemsize * width), strides=(stride, 1))
        array = np.ascontiguousarray(rows).view(dtype).reshape(count, width)
    return array


def _node_matrix(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.array(node["matrix"], dtype=np.float64).reshape(4, 4).T          # column-major
    matrix = np.eye(4)
    if "scale" in node:
        matrix = np.diag([*node["scale"], 1.0]) @ matrix
    if "rotation" in node:
        x, y, z, w = node["rotation"]
        rotation = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                             [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                             [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
        block = np.eye(4)
        block[:3, :3] = rotation
        matrix = block @ matrix
    if "translation" in node:
        block = np.eye(4)
        block[:3, 3] = node["translation"]
        matrix = block @ matrix
    return matrix


def read_gltf(path: Path) -> Model:
    data = path.read_bytes()
    binary_chunk = None
    if data[:4] == b"glTF":
        version, length = struct.unpack_from("<II", data, 4)
        if version != 2:
            raise MeshError(f"glTF version {version} not supported (2 only)")
        offset, document = 12, None
        while offset + 8 <= min(length, len(data)):
            chunk_length, chunk_type = struct.unpack_from("<II", data, offset)
            chunk = data[offset + 8: offset + 8 + chunk_length]
            if chunk_type == 0x4E4F534A:
                document = json.loads(chunk.decode("utf-8"))
            elif chunk_type == 0x004E4942:
                binary_chunk = chunk
            offset += 8 + chunk_length
        if document is None:
            raise MeshError("GLB without a JSON chunk")
        model = Model(source_format="GLB", up_axis="Y", units="m")
    else:
        try:
            document = json.loads(data.decode("utf-8"))
        except ValueError as exc:
            raise MeshError(f"not a glTF file: {exc}") from exc
        model = Model(source_format="glTF", up_axis="Y", units="m")
    asset = document.get("asset", {})
    model.info["generator"] = asset.get("generator", "")
    model.info["version"] = asset.get("version", "")
    required = document.get("extensionsRequired", [])
    if any("draco" in name.lower() or "meshopt" in name.lower() for name in required):
        raise MeshError(f"compressed meshes ({', '.join(required)}) are not supported")
    buffers = _gltf_buffers(path, document, binary_chunk)
    materials = document.get("materials", [])
    meshes = document.get("meshes", [])
    model.info["materials"] = [m.get("name", f"material {i}") for i, m in enumerate(materials)]

    triangles = [0]

    def add_mesh(mesh_index: int, matrix: np.ndarray, node_name: str) -> None:
        mesh = meshes[mesh_index]
        for primitive_index, primitive in enumerate(mesh.get("primitives", [])):
            if primitive.get("mode", 4) != 4:
                model.notes.append(f"{node_name}: a primitive that is not made of triangles was skipped")
                continue
            if "POSITION" not in primitive.get("attributes", {}):
                continue
            positions = _accessor(document, buffers, primitive["attributes"]["POSITION"]).astype(np.float64)
            if "indices" in primitive:
                faces = _accessor(document, buffers, primitive["indices"]).reshape(-1).astype(np.int64)
            else:
                faces = np.arange(len(positions), dtype=np.int64)
            faces = faces[: len(faces) // 3 * 3].reshape(-1, 3)
            triangles[0] += len(faces)            # every instance counts towards the cap (review 2026-10-29)
            _check_triangles(triangles[0])
            colour = None
            if "material" in primitive and primitive["material"] < len(materials):
                factor = materials[primitive["material"]].get("pbrMetallicRoughness", {}).get("baseColorFactor")
                colour = parse_color(factor) if factor else None
            name = node_name if len(mesh.get("primitives", [])) == 1 else f"{node_name} [{primitive_index}]"
            material = materials[primitive["material"]].get("name", "") if "material" in primitive and primitive["material"] < len(materials) else ""
            model.parts.append(as_part(name, _apply(matrix, positions), faces, colour, material))

    nodes = document.get("nodes", [])
    scenes = document.get("scenes", [])
    if nodes and scenes:
        roots = scenes[document.get("scene", 0)].get("nodes", [])
        visited: set[int] = set()

        def visit(index: int, parent: np.ndarray, depth: int = 0) -> None:
            # glTF nodes form trees (a node has one parent): a node met again is a cycle or a hostile repeat, and
            # following it would multiply the work exponentially
            if depth > 64 or not 0 <= index < len(nodes) or index in visited or len(model.parts) >= MAX_GLTF_PARTS:
                return
            visited.add(index)
            node = nodes[index]
            matrix = parent @ _node_matrix(node)
            if "mesh" in node:
                add_mesh(node["mesh"], matrix, node.get("name") or meshes[node["mesh"]].get("name") or f"node {index}")
            for child in node.get("children", []):
                visit(child, matrix, depth + 1)

        for root in roots:
            visit(root, np.eye(4))
        model.info["nodes"] = len(nodes)
    else:
        for index, mesh in enumerate(meshes):
            add_mesh(index, np.eye(4), mesh.get("name") or f"mesh {index}")
    if not model.parts:
        raise MeshError("glTF without triangle meshes")
    return model
