"""Mesh readers: STL (binary / ascii), OBJ (+ MTL colours), PLY (ascii / binary), OFF."""

from __future__ import annotations

import re
import struct
from pathlib import Path

import numpy as np

from engine.formats.mesh3d.mesh import Model, as_part

from engine.formats.mesh3d.readers.common import MeshError, _check_triangles, _sibling


# --------------------------------------------------------------------------- #
# STL
# --------------------------------------------------------------------------- #

STL_RECORD = np.dtype([("normal", "<f4", 3), ("vertices", "<f4", (3, 3)), ("attribute", "<u2")])


def read_stl(path: Path) -> Model:
    data = path.read_bytes()
    # STL stores no unit: millimetres are the printing convention (slicers read it so)
    model = Model(source_format="STL", up_axis="Z", units="mm", notes=["STL stores no unit: millimetres assumed"])
    if len(data) >= 84:
        count = struct.unpack_from("<I", data, 80)[0]
        if 84 + 50 * count == len(data):
            records = np.frombuffer(data, dtype=STL_RECORD, count=count, offset=84)
            triangles = records["vertices"].astype(np.float64)
            header = data[:80].split(b"\x00")[0].decode("ascii", "replace").strip()
            model.info["header"] = header
            model.info["encoding"] = "binary"
            model.parts.append(as_part(path.stem, triangles.reshape(-1, 3), np.arange(len(triangles) * 3).reshape(-1, 3)))
            return model
    text = data.decode("ascii", "replace")
    if not text.lstrip().lower().startswith("solid"):
        raise MeshError("not an STL file (neither the binary size nor an ascii 'solid' header)")
    model.info["encoding"] = "ascii"
    for match in re.finditer(r"solid[ \t]*([^\n\r]*)(.*?)endsolid", text, re.DOTALL | re.IGNORECASE):
        numbers = re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", match.group(2), re.IGNORECASE)
        if not numbers:
            continue
        vertices = np.array(numbers, dtype=np.float64)
        usable = len(vertices) // 3 * 3
        model.parts.append(as_part(match.group(1).strip() or path.stem, vertices[:usable],
                                   np.arange(usable).reshape(-1, 3)))
    if not model.parts:
        raise MeshError("ascii STL without facets")
    return model


# --------------------------------------------------------------------------- #
# OBJ (+ MTL)
# --------------------------------------------------------------------------- #

def _read_mtl(path: Path) -> dict[str, tuple]:
    """Material name -> RGBA from the diffuse colour (Kd) and the opacity (d, or Tr = 1 - d)."""
    colours: dict[str, list[float]] = {}
    current = None
    for line in path.read_text(errors="replace").splitlines():
        words = line.split()
        if not words:
            continue
        try:
            if words[0] == "newmtl" and len(words) > 1:
                current = " ".join(words[1:])
                colours[current] = [0.8, 0.8, 0.8, 1.0]
            elif current and words[0] == "Kd" and len(words) >= 4:
                colours[current][:3] = [float(words[1]), float(words[2]), float(words[3])]
            elif current and words[0] == "d" and len(words) >= 2:
                colours[current][3] = float(words[1])
            elif current and words[0] == "Tr" and len(words) >= 2:
                colours[current][3] = 1.0 - float(words[1])
        except ValueError:
            continue
    return {name: tuple(min(1.0, max(0.0, v)) for v in rgba) for name, rgba in colours.items()}


def read_obj(path: Path) -> Model:
    model = Model(source_format="OBJ", up_axis="Y")
    vertices: list[tuple[float, float, float]] = []
    groups: dict[tuple[str, str], list[list[int]]] = {}
    order: list[tuple[str, str]] = []
    name, material = path.stem, ""
    libraries: list[str] = []
    total = 0
    with path.open("r", errors="replace") as handle:
        for line in handle:
            if not line or line[0] == "#":
                continue
            words = line.split()
            if not words:
                continue
            keyword = words[0]
            if keyword == "v" and len(words) >= 4:
                try:
                    vertices.append((float(words[1]), float(words[2]), float(words[3])))
                except ValueError:
                    continue
            elif keyword == "f" and len(words) >= 4:
                indices = []
                for word in words[1:]:
                    head = word.split("/")[0]
                    try:
                        index = int(head)
                    except ValueError:
                        indices = []
                        break
                    indices.append(index - 1 if index > 0 else len(vertices) + index)
                key = (name, material)
                if key not in groups:
                    groups[key] = []
                    order.append(key)
                total += max(0, len(indices) - 2)
                _check_triangles(total)
                for i in range(1, len(indices) - 1):        # fan triangulation of polygons
                    groups[key].append([indices[0], indices[i], indices[i + 1]])
            elif keyword in ("o", "g") and len(words) > 1:
                name = " ".join(words[1:])
            elif keyword == "usemtl" and len(words) > 1:
                material = " ".join(words[1:])
            elif keyword == "mtllib" and len(words) > 1:
                libraries.append(" ".join(words[1:]))
    colours: dict[str, tuple] = {}
    for library in libraries:
        mtl = _sibling(path, library)
        if mtl is not None:
            colours.update(_read_mtl(mtl))
        else:
            model.notes.append(f"material library {library} not found next to the file")
    array = np.array(vertices, dtype=np.float64).reshape(-1, 3)
    for key in order:
        part_name, part_material = key
        faces = np.array(groups[key], dtype=np.int64).reshape(-1, 3)
        used = np.unique(faces)
        if not len(used):
            continue
        remap = np.full(len(array), -1, dtype=np.int64)
        valid_used = used[(used >= 0) & (used < len(array))]
        remap[valid_used] = np.arange(len(valid_used))
        faces = faces[((faces >= 0) & (faces < len(array))).all(axis=1)]
        label = part_name if not part_material or len({m for n, m in order if n == part_name}) == 1 else f"{part_name} ({part_material})"
        model.parts.append(as_part(label, array[valid_used], remap[faces], colours.get(part_material), part_material))
    if libraries:
        model.info["materials"] = sorted(m for m in colours)
    if not model.parts:
        raise MeshError("OBJ without faces")
    return model


# --------------------------------------------------------------------------- #
# PLY
# --------------------------------------------------------------------------- #

PLY_TYPES = {"char": "i1", "int8": "i1", "uchar": "u1", "uint8": "u1", "short": "i2", "int16": "i2", "ushort": "u2",
             "uint16": "u2", "int": "i4", "int32": "i4", "uint": "u4", "uint32": "u4", "float": "f4", "float32": "f4",
             "double": "f8", "float64": "f8"}


def read_ply(path: Path) -> Model:
    data = path.read_bytes()
    end = data.find(b"end_header")
    if not data.startswith(b"ply") or end < 0:
        raise MeshError("not a PLY file")
    body_start = data.index(b"\n", end) + 1
    header = data[:end].decode("ascii", "replace").splitlines()
    encoding, elements = "ascii", []
    for line in header:
        words = line.split()
        if not words:
            continue
        if words[0] == "format":
            encoding = words[1]
        elif words[0] == "element":
            elements.append({"name": words[1], "count": int(words[2]), "properties": []})
        elif words[0] == "property" and elements:
            if words[1] == "list":
                elements[-1]["properties"].append((words[4], "list", PLY_TYPES.get(words[2], "u1"), PLY_TYPES.get(words[3], "i4")))
            else:
                elements[-1]["properties"].append((words[2], PLY_TYPES.get(words[1], "f4"), None, None))
    for element in elements:                  # every value takes a byte at least: a count beyond the file is refused
        if element["count"] < 0 or element["count"] * len(element["properties"]) > len(data) - body_start:
            raise MeshError(f"PLY element {element['name']}: {element['count']:,} rows do not fit in the file "
                            "(review 2026-10-29)")
    model = Model(source_format="PLY", up_axis="Z", info={"encoding": encoding})
    vertices = colours = faces = None
    if encoding == "ascii":
        tokens = data[body_start:].split()
        position = 0
        for element in elements:
            rows = []
            for _ in range(element["count"] if element["properties"] else 0):
                row = []
                for prop in element["properties"]:
                    if prop[1] == "list":
                        count = int(float(tokens[position]))
                        row.append([float(t) for t in tokens[position + 1: position + 1 + count]])
                        position += 1 + count
                    else:
                        row.append(float(tokens[position]))
                        position += 1
                rows.append(row)
            vertices, colours, faces = _ply_element(element, rows, vertices, colours, faces)
    else:
        order = "<" if encoding == "binary_little_endian" else ">"
        offset = body_start
        for element in elements:
            props = element["properties"]
            if all(p[1] != "list" for p in props):
                dtype = np.dtype([(p[0], order + p[1]) for p in props])
                table = np.frombuffer(data, dtype=dtype, count=element["count"], offset=offset)
                offset += dtype.itemsize * element["count"]
                rows = table
            else:
                rows, offset = _ply_binary_lists(data, offset, element, order)
            vertices, colours, faces = _ply_element(element, rows, vertices, colours, faces)
    if vertices is None or faces is None:
        raise MeshError("PLY without vertices or faces (a point cloud has no surface to measure)")
    colour = tuple(float(c) for c in colours.mean(axis=0)) + (1.0,) if colours is not None and len(colours) else None
    model.parts.append(as_part(path.stem, vertices, faces, colour))
    return model


def _ply_binary_lists(data: bytes, offset: int, element: dict, order: str):
    """Elements with list properties: fast path when every list has 3 items (triangles), else one by one."""
    props = element["properties"]
    count = element["count"]
    if len(props) == 1 and props[0][1] == "list":
        count_type, item_type = np.dtype(order + props[0][2]), np.dtype(order + props[0][3])
        dtype = np.dtype([("n", count_type), ("items", item_type, 3)])
        if count and offset + dtype.itemsize * count <= len(data):
            table = np.frombuffer(data, dtype=dtype, count=count, offset=offset)
            if (table["n"] == 3).all():
                return [[row] for row in table["items"].astype(np.int64)], offset + dtype.itemsize * count
    rows = []
    for _ in range(count):
        row = []
        for prop in props:
            if prop[1] == "list":
                count_type, item_type = np.dtype(order + prop[2]), np.dtype(order + prop[3])
                items = int(np.frombuffer(data, dtype=count_type, count=1, offset=offset)[0])
                offset += count_type.itemsize
                row.append(np.frombuffer(data, dtype=item_type, count=items, offset=offset).astype(np.int64).tolist())
                offset += item_type.itemsize * items
            else:
                kind = np.dtype(order + prop[1])
                row.append(float(np.frombuffer(data, dtype=kind, count=1, offset=offset)[0]))
                offset += kind.itemsize
        rows.append(row)
    return rows, offset


def _ply_element(element, rows, vertices, colours, faces):
    names = [p[0] for p in element["properties"]]
    if element["name"] == "vertex":
        if isinstance(rows, np.ndarray):
            vertices = np.stack([rows["x"], rows["y"], rows["z"]], axis=1).astype(np.float64)
            if {"red", "green", "blue"} <= set(names):
                colours = np.stack([rows["red"], rows["green"], rows["blue"]], axis=1).astype(np.float64) / 255.0
        else:
            index = {name: i for i, name in enumerate(names)}
            vertices = np.array([[row[index["x"]], row[index["y"]], row[index["z"]]] for row in rows], dtype=np.float64)
            if {"red", "green", "blue"} <= set(names):
                colours = np.array([[row[index[c]] for c in ("red", "green", "blue")] for row in rows], dtype=np.float64) / 255.0
    elif element["name"] == "face":
        list_index = next((i for i, p in enumerate(element["properties"]) if p[1] == "list"), None)
        if list_index is not None:
            triangles = []
            for row in rows:
                polygon = [int(v) for v in row[list_index]]
                triangles += [[polygon[0], polygon[i], polygon[i + 1]] for i in range(1, len(polygon) - 1)]
                _check_triangles(len(triangles))
            faces = np.array(triangles, dtype=np.int64).reshape(-1, 3)
    return vertices, colours, faces


# --------------------------------------------------------------------------- #
# OFF
# --------------------------------------------------------------------------- #

def read_off(path: Path) -> Model:
    lines = [line.split("#")[0].strip() for line in path.read_text(errors="replace").splitlines()]
    tokens = " ".join(line for line in lines if line).split()
    if not tokens or not tokens[0].upper().endswith("OFF"):
        raise MeshError("not an OFF file")
    header = tokens[0]
    position = 1
    vertex_count, face_count = int(tokens[position]), int(tokens[position + 1])
    position += 3
    if not 0 <= vertex_count <= len(tokens) or not 0 <= face_count <= len(tokens):
        raise MeshError("OFF counts larger than the file")
    per_vertex = 3
    if "C" in header.upper()[:-3]:
        # RGBA (7 values) or RGB (6): the size that leaves room for the faces (review 2026-10-29)
        rgba = position + vertex_count * 7
        per_vertex = 7 if (len(tokens) - position >= vertex_count * 7 + face_count * 4 and (
            not face_count or (_is_int(tokens[rgba]) and _fits(tokens, rgba)))) else 6
    vertices = np.array(tokens[position: position + vertex_count * per_vertex], dtype=np.float64).reshape(vertex_count, per_vertex)[:, :3]
    position += vertex_count * per_vertex
    rows = _off_face_rows(tokens[position:], face_count)
    triangles = []
    for row in rows:
        count = int(row[0])
        polygon = [int(t) for t in row[1: 1 + count]]   # what follows the indices is the optional face colour
        triangles += [[polygon[0], polygon[i], polygon[i + 1]] for i in range(1, len(polygon) - 1)]
        _check_triangles(len(triangles))
    model = Model(source_format="OFF", up_axis="Z")
    model.parts.append(as_part(path.stem, vertices, triangles))
    return model


def _is_int(text: str) -> bool:
    return bool(re.fullmatch(r"-?\d+", text))


def _off_face_rows(tokens: list[str], face_count: int) -> list[list[str]]:
    """The face lines of an OFF body. A face may end with a colour of 3 or 4 values, integers (0-255) as well as
    floats, so a token is the next count only when the face_count faces then exactly use the tokens left; the
    reader took integer colours for the next face before (review 2026-10-29)."""
    rows, position = [], 0
    for number in range(face_count):
        if position >= len(tokens):
            raise MeshError(f"OFF face {number + 1} missing")
        count = int(tokens[position])
        end = position + 1 + count
        if number == face_count - 1:
            rows.append(tokens[position:])
            break
        extra = 0
        for colour in (0, 3, 4):
            if end + colour < len(tokens) and _is_int(tokens[end + colour]) and _fits(tokens, end + colour):
                extra = colour
                break
        rows.append(tokens[position: end + extra])
        position = end + extra
    return rows


def _fits(tokens: list[str], position: int) -> bool:
    """True when the next token is a plausible polygon size of the next face."""
    count = int(tokens[position])
    return 3 <= count and position + 1 + count <= len(tokens) and all(_is_int(t) for t in tokens[position + 1:
                                                                                                position + 1 + count])
