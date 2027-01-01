"""
The parts of an object built by code the model wrote (TODO_LIST OBJ-1), read back from its checked mesh (pure
Python, no bpy): the objects kit places them like a procedural builder's parts.

    load(entry, item) -> [Part] | None

entry: the objects step's snippets[id], {"path": object.json, "sha256"}; item: the plan's object. The file must be
the very one the engine checked (its sha256), else None and the kit draws a placeholder with a note. Each part keeps
its own material and colour; the colour or material the request asked goes on the main part (the largest), never
on every part. The parts are fitted to the size the layout placed (lib_registry.normalise): origin at the bottom
centre, front +X, as every library object.
"""

from __future__ import annotations

import hashlib
import json

from .lib_parts import Part
from .lib_registry import normalise


def _volume(part: Part) -> float:
    xs, ys, zs = zip(*part.mesh[0])
    return (max(xs) - min(xs)) * (max(ys) - min(ys)) * (max(zs) - min(zs))


def load(entry: dict | None, item: dict) -> list[Part] | None:
    """The object's parts at the item's size, or None when its file is missing or not the one checked."""
    if not entry:
        return None
    try:
        with open(str(entry["path"]), "rb") as handle:
            data = handle.read()
    except (OSError, KeyError):
        return None
    if hashlib.sha256(data).hexdigest() != entry.get("sha256"):
        return None
    try:
        found = json.loads(data.decode("utf-8"))
        parts = [Part(name=str(p["name"]), mesh=([tuple(v) for v in p["verts"]], [tuple(f) for f in p["faces"]]),
                      material=str(p.get("material") or item.get("material") or "plastic"),
                      color=tuple(p.get("color") or item["color"]), smooth=bool(p.get("smooth")))
                 for p in found["parts"] if p.get("verts") and p.get("faces")]
    except (ValueError, KeyError, TypeError):
        return None
    if not parts:
        return None
    main = max(parts, key=_volume)
    if item.get("color_asked"):
        main.color = tuple(item["color"])
    if item.get("material_asked") and item.get("material"):
        main.material = str(item["material"])
    return normalise(parts, tuple(float(v) for v in item["size"]))
