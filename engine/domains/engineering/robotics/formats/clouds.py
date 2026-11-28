"""Point clouds: .pcd (ASCII / binary), .ply, the .las / .laz header."""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np

from engine.domains.engineering.robotics import RoboticsError

from engine.domains.engineering.robotics.formats.common import (
    MAX_READ,
)


# --------------------------------------------------------------------------- #
# Point clouds
# --------------------------------------------------------------------------- #

PCD_TYPES = {("F", 4): "<f4", ("F", 8): "<f8", ("U", 1): "u1", ("U", 2): "<u2", ("U", 4): "<u4", ("I", 1): "i1",
             ("I", 2): "<i2", ("I", 4): "<i4", ("U", 8): "<u8", ("I", 8): "<i8"}


def _cloud_stats(xyz: np.ndarray) -> dict:
    good = xyz[np.all(np.isfinite(xyz), axis=1)]
    if not len(good):
        return {"valid_points": 0}
    return {"valid_points": int(len(good)), "bounding_box_min": good.min(axis=0).tolist(),
            "bounding_box_max": good.max(axis=0).tolist(), "size": (good.max(axis=0) - good.min(axis=0)).tolist(),
            "centroid": good.mean(axis=0).tolist()}


def read_pcd(path: Path) -> dict:
    data = path.read_bytes()[:MAX_READ]
    header: dict[str, list[str]] = {}
    offset = 0
    for raw in data.split(b"\n"):
        offset += len(raw) + 1
        line = raw.decode("ascii", errors="replace").strip()
        if not line or line.startswith("#"):
            continue
        key, *values = line.split()
        header[key.upper()] = values
        if key.upper() == "DATA":
            break
    if "FIELDS" not in header or "DATA" not in header:
        raise RoboticsError("not a PCD file (FIELDS / DATA missing)")
    fields = header["FIELDS"]
    sizes = [int(v) for v in header.get("SIZE", ["4"] * len(fields))]
    types = header.get("TYPE", ["F"] * len(fields))
    counts = [int(v) for v in header.get("COUNT", ["1"] * len(fields))]
    points = int(header.get("POINTS", [0])[0] or 0) or int(header["WIDTH"][0]) * int(header.get("HEIGHT", [1])[0])
    mode = header["DATA"][0].lower()
    result = {"format": "PCD", "version": " ".join(header.get("VERSION", [])), "fields": fields, "points": points,
              "width": int(header.get("WIDTH", [points])[0]), "height": int(header.get("HEIGHT", [1])[0]),
              "organized": int(header.get("HEIGHT", [1])[0]) > 1, "data": mode,
              "viewpoint": header.get("VIEWPOINT")}
    if not {"x", "y", "z"} <= set(fields):
        return result
    if mode == "ascii":
        rows = [r.split() for r in data[offset:].decode("ascii", errors="replace").splitlines() if r.strip()]
        columns = []
        for name, count in zip(fields, counts):
            columns += [name] + ["_"] * (count - 1)
        table = np.array([[float(v) for v in r[:len(columns)]] for r in rows[:points]])
        xyz = table[:, [columns.index(c) for c in "xyz"]]
    elif mode == "binary":
        dtype = np.dtype([(f"{name}{i}" if count > 1 else name, PCD_TYPES[(kind, size)])
                          for name, kind, size, count in zip(fields, types, sizes, counts) for i in range(count)])
        table = np.frombuffer(data[offset:offset + points * dtype.itemsize], dtype=dtype)
        xyz = np.stack([table[c].astype(float) for c in "xyz"], axis=1)
    else:
        result["note"] = "binary_compressed PCD (LZF): open it with Open3D in run_python for the coordinates"
        return result
    result.update(_cloud_stats(xyz))
    result["check"] = {"method": "points read = POINTS of the header", "agrees": len(xyz) == points}
    return result


def read_ply_cloud(path: Path) -> dict:
    """PLY vertices (ASCII or binary) and the face count: point clouds have no faces."""
    from engine.formats.mesh3d.readers import PLY_TYPES

    data = path.read_bytes()[:MAX_READ]
    end = data.find(b"end_header")
    if not data.startswith(b"ply") or end < 0:
        raise RoboticsError("not a PLY file")
    body = data.index(b"\n", end) + 1
    lines = data[:end].decode("ascii", "replace").splitlines()
    fmt = next((ln.split()[1] for ln in lines if ln.startswith("format")), "ascii")
    elements: list[tuple[str, int, list[tuple[str, str]]]] = []
    for line in lines:
        parts = line.split()
        if parts[:1] == ["element"]:
            elements.append((parts[1], int(parts[2]), []))
        elif parts[:1] == ["property"] and elements:
            elements[-1][2].append((parts[-1], " ".join(parts[1:-1])))
    vertex = next((e for e in elements if e[0] == "vertex"), None)
    faces = next((e[1] for e in elements if e[0] == "face"), 0)
    if vertex is None or elements[0][0] != "vertex" or any(kind.startswith("list") for _, kind in vertex[2]):
        raise RoboticsError("PLY without a leading vertex element")
    names = [name for name, _ in vertex[2]]
    if not {"x", "y", "z"} <= set(names):
        raise RoboticsError("PLY vertices without x / y / z")
    if fmt == "ascii":
        rows = data[body:].decode("ascii", "replace").split("\n")[:vertex[1]]
        table = np.array([[float(v) for v in row.split()[:len(names)]] for row in rows if row.strip()])
        vertices = table[:, [names.index(c) for c in "xyz"]] if len(table) else np.zeros((0, 3))
    else:
        order = "<" if "little" in fmt else ">"
        dtype = np.dtype([(name, order + PLY_TYPES[kind]) for name, kind in vertex[2]])
        table = np.frombuffer(data[body:body + vertex[1] * dtype.itemsize], dtype=dtype)
        vertices = np.stack([table[c].astype(float) for c in "xyz"], axis=1)
    return {"format": "PLY", "points": int(len(vertices)), "faces": int(faces),
            "kind": "mesh" if faces else "point cloud", **_cloud_stats(vertices)}


def read_las(path: Path) -> dict:
    """LAS / LAZ public header (the points of a .laz need laspy with lazrs)."""
    with path.open("rb") as handle:
        head = handle.read(375)
    if head[:4] != b"LASF":
        raise RoboticsError("not a LAS / LAZ file (no LASF signature)")
    if len(head) < 227:
        raise RoboticsError("truncated LAS / LAZ header")
    major, minor = head[24], head[25]
    point_format = head[104] & 0x3F
    compressed = bool(head[104] & 0x80) or path.suffix.lower() == ".laz"
    count = struct.unpack_from("<I", head, 107)[0]
    if (major, minor) >= (1, 4) and len(head) >= 255:
        count = struct.unpack_from("<Q", head, 247)[0] or count
    scale = struct.unpack_from("<3d", head, 131)
    max_x, min_x, max_y, min_y, max_z, min_z = struct.unpack_from("<6d", head, 179)
    return {"format": "LAZ" if compressed else "LAS", "version": f"{major}.{minor}", "point_format": point_format,
            "points": int(count), "scale": list(scale), "bounding_box_min": [min_x, min_y, min_z],
            "bounding_box_max": [max_x, max_y, max_z],
            "size": [max_x - min_x, max_y - min_y, max_z - min_z],
            "system_identifier": head[26:58].rstrip(b"\0").decode("ascii", "replace"),
            "generating_software": head[58:90].rstrip(b"\0").decode("ascii", "replace")}
