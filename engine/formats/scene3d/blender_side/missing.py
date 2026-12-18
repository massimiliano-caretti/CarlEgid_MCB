"""
What the plan asked for and Blender could not load (runs inside Blender; no bpy here): every installed model, sky
(HDRI) and texture of every library (Poly Haven, Quaternius, the person's own downloads) that a kit had to leave out,
with what stood in for it. Nothing is ever dropped in silence: main.py sends the list to the engine with the "built"
event, and the tool's answer says it.

    record(kind, ident, path, stand_in, reason="file not found")    a kit could not load something
    taken() -> [{"kind", "id", "path", "stand_in", "reason"}]        what was recorded, once each, in order
    reset()                                                          a new job

Live 2026-12-17 the assets folder reached Blender as "~/.local/...": the HDRI sky, the ground's textures and the
materials' textures were all left out without a word, and the scene rendered dark and flat.
"""

from __future__ import annotations

_FOUND: dict[tuple[str, str], dict] = {}


def record(kind: str, ident: str, path: str, stand_in: str, reason: str = "file not found") -> None:
    """One thing the plan asked for that Blender could not load (the first record of a kind and id is kept)."""
    key = (str(kind), str(ident or path))
    if key not in _FOUND:
        _FOUND[key] = {"kind": str(kind), "id": str(ident or ""), "path": str(path or ""),
                       "stand_in": str(stand_in), "reason": str(reason)[:160]}


def taken() -> list[dict]:
    return list(_FOUND.values())


def reset() -> None:
    _FOUND.clear()
