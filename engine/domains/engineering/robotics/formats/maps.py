"""Occupancy maps (.yaml + .pgm): size, resolution, origin, free / occupied / unknown cells."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from engine.domains.engineering.robotics import RoboticsError


# --------------------------------------------------------------------------- #
# Occupancy maps
# --------------------------------------------------------------------------- #

def read_pgm(path: Path) -> np.ndarray:
    data = path.read_bytes()
    tokens: list[bytes] = []
    index = 0
    while len(tokens) < 4:
        while index < len(data) and data[index:index + 1].isspace():
            index += 1
        if data[index:index + 1] == b"#":
            index = data.index(b"\n", index) + 1
            continue
        start = index
        while index < len(data) and not data[index:index + 1].isspace():
            index += 1
        tokens.append(data[start:index])
    magic, width, height, maxval = tokens[0], int(tokens[1]), int(tokens[2]), int(tokens[3])
    if magic == b"P5":
        dtype = np.uint8 if maxval < 256 else np.dtype(">u2")
        size = width * height * (1 if maxval < 256 else 2)
        pixels = np.frombuffer(data[index + 1:index + 1 + size], dtype=dtype)
    elif magic == b"P2":
        pixels = np.array(data[index:].split()[:width * height], dtype=int)
    else:
        raise RoboticsError("only PGM images (P2 / P5) are read as maps")
    if pixels.size != width * height:
        raise RoboticsError("the PGM image is truncated")
    return pixels.reshape(height, width).astype(float) / maxval


def occupancy_map(path: Path) -> dict:
    """A ROS map_server map: the .yaml (with its image) or the .pgm alone (default thresholds)."""
    import yaml

    meta: dict[str, Any] = {"resolution": None, "origin": [0, 0, 0], "negate": 0, "occupied_thresh": 0.65,
                            "free_thresh": 0.196}
    if path.suffix.lower() in (".yaml", ".yml"):
        loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if "image" not in loaded:
            raise RoboticsError("not a map YAML (no image key)")
        meta.update(loaded)
        image = (path.parent / str(loaded["image"])).resolve()
    else:
        image = path
    if not image.exists():
        raise RoboticsError(f"map image not found: {image}")
    if image.suffix.lower() != ".pgm":
        raise RoboticsError("the map image is not a PGM: convert it, or read it with analyze_image")
    pixels = read_pgm(image)
    occ = pixels if int(meta.get("negate") or 0) else 1.0 - pixels         # probability of occupancy
    occupied = occ > float(meta["occupied_thresh"])
    free = occ < float(meta["free_thresh"])
    unknown = ~(occupied | free)
    res = float(meta["resolution"]) if meta.get("resolution") else None
    height, width = pixels.shape
    result = {"format": "occupancy map", "image": str(image), "width_cells": width, "height_cells": height,
              "cells": {"free": int(free.sum()), "occupied": int(occupied.sum()), "unknown": int(unknown.sum())},
              "thresholds": {"occupied": meta["occupied_thresh"], "free": meta["free_thresh"],
                             "negate": meta.get("negate", 0)},
              "origin": meta.get("origin"), "_occupied": occupied | unknown, "_free": free}
    if res:
        result.update({"resolution_m": res, "size_m": [width * res, height * res],
                       "free_area_m2": float(free.sum()) * res * res, "mapped_fraction": float(1 - unknown.mean())})
    else:
        result["warning"] = "no resolution (the .yaml is missing): sizes in cells only"
    return result
