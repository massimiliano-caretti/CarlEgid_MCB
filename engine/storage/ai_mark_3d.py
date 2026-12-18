"""
The "AI-generated" mark of the 3D meshes CarlEgid generates (TODO_LIST OBJ-2, the owner's answer of 2026-12-18).

Same rule as the other media (ai_mark.py): the mark goes into the file's own metadata, written by the code and never
by a model, and the geometry keeps the same bytes.

  glb(data)    glTF binary: the JSON chunk's `asset.generator` keeps the exporter's own name and gains CarlEgid's,
               and `asset.extras` gains the IPTC DigitalSourceType of the other formats. The BIN chunk and any
               further chunk are copied unchanged; growing the JSON chunk is safe because a bufferView's offset is
               counted inside its buffer, never from the start of the file.
  gltf(data)   the same on the JSON of a .gltf file (its .bin, when it has one, is not touched). Indented again when
               the file was indented, compact when it was compact, so the file's shape does not change around the
               mark.

  blend_fields(route)   the same fields for a .blend, which only Blender can write: they are set inside the
               Blender run before the file is saved (scene3d/blender_side/ai_mark_blend.py for the 3D scenes, the
               create_3d_model script of mesh3d/scene/writers.py), as a scene property and a text datablock.

Both are idempotent (a file already carrying the mark comes back unchanged) and both refuse, with NotSupported, a
file that is not a glTF or whose `asset` is missing: a mark is never written by inventing the structure around it.

A mesh built by a procedural builder and a mesh reconstructed from a photograph are both generated, so both are
marked; what tells them apart is `extras["carlegid:route"]`, which the caller passes (library | code | photo). Only
"photo" invents geometry the request never described, and the user is told so where it is used
(engine/formats/mesh3d/route_notice.py). The one writer of "photo" is engine/tools/media/photo3d.py, behind the
likeness guard (engine/security/guards/likeness_guard.py, OBJ-4); there a failed mark fails the whole result.
"""

from __future__ import annotations

import json
import struct

from engine.storage.ai_mark_formats import DIGITAL_SOURCE_TYPE, TEXT, NotSupported

GLB_MAGIC = b"glTF"
JSON_CHUNK, BIN_CHUNK = 0x4E4F534A, 0x004E4942
HEADER = 12                                      # magic, version, length
CHUNK_HEADER = 8                                 # length, type
SOURCE_KEY = "Iptc4xmpExt:DigitalSourceType"
CREATOR_KEY, COMMENT_KEY, ROUTE_KEY = "xmp:CreatorTool", "carlegid:comment", "carlegid:route"
CREATOR = "CarlEgid"
GENERATOR_MARK = "CarlEgid (AI-generated)"
ROUTES = ("library", "code", "photo")            # procedural builder | code written by the model | from a photograph
BLEND_PROPERTY, BLEND_TEXT = "carlegid_ai_mark", "CarlEgid AI mark"     # where a .blend carries the mark


def _marked(asset: dict) -> bool:
    """Whether this glTF `asset` already carries the mark."""
    extras = asset.get("extras")
    return isinstance(extras, dict) and extras.get(SOURCE_KEY) == DIGITAL_SOURCE_TYPE


def _fields(route: str = "") -> dict:
    """The mark's own fields (the glTF extras; a .blend's property adds its "generator")."""
    found = {SOURCE_KEY: DIGITAL_SOURCE_TYPE, CREATOR_KEY: CREATOR, COMMENT_KEY: TEXT}
    if route:
        found[ROUTE_KEY] = route
    return found


def blend_fields(route: str) -> dict:
    """The fields a .blend carries (module docstring); Blender appends its own version to "generator"."""
    if route not in ROUTES:
        raise ValueError(f"unknown 3D route {route!r}: use one of {ROUTES}")
    return {"generator": GENERATOR_MARK, **_fields(route)}


def _mark_asset(asset: dict, route: str = "") -> None:
    """The mark added to a glTF `asset` in place, keeping what the exporter wrote."""
    extras = asset.get("extras")
    if not isinstance(extras, dict):
        extras = {}
    extras.update(_fields(route))
    asset["extras"] = extras
    generator = str(asset.get("generator") or "").strip()
    if GENERATOR_MARK not in generator:
        asset["generator"] = f"{generator} + {GENERATOR_MARK}" if generator else GENERATOR_MARK


def _document(data: bytes) -> dict:
    """The parsed glTF JSON, or NotSupported when it is not one."""
    try:
        document = json.loads(data.decode("utf-8"))
    except Exception as exc:
        raise NotSupported(f"not glTF JSON: {type(exc).__name__}") from exc
    if not isinstance(document, dict):
        raise NotSupported("glTF JSON that is not an object")
    if not isinstance(document.get("asset"), dict):
        raise NotSupported("a glTF without its asset object")
    return document


def _chunks(data: bytes) -> list[tuple[int, bytes]]:
    """[(type, payload with its padding)] of a GLB, in order."""
    found, at = [], HEADER
    while at + CHUNK_HEADER <= len(data):
        length, kind = struct.unpack_from("<II", data, at)
        start = at + CHUNK_HEADER
        if length > len(data) - start:
            raise NotSupported("a GLB chunk longer than the file")
        found.append((kind, data[start:start + length]))
        at = start + length
    return found


def _padded(payload: bytes, filler: bytes) -> bytes:
    """The payload padded to a multiple of four, as a GLB chunk must be."""
    missing = (-len(payload)) % 4
    return payload + filler * missing


def glb(data: bytes, route: str = "") -> bytes:
    """A glTF binary with the mark in its JSON chunk; unchanged when it already carries it."""
    if not data.startswith(GLB_MAGIC):
        raise NotSupported("not a GLB")
    if len(data) < HEADER:
        raise NotSupported("a GLB shorter than its header")
    version, = struct.unpack_from("<I", data, 4)
    if version != 2:
        raise NotSupported(f"GLB version {version}")
    chunks = _chunks(data)
    if not chunks or chunks[0][0] != JSON_CHUNK:
        raise NotSupported("a GLB whose first chunk is not JSON")
    document = _document(chunks[0][1])
    if _marked(document["asset"]):
        return data
    _mark_asset(document["asset"], route)
    body = _padded(json.dumps(document, separators=(",", ":"), ensure_ascii=False).encode("utf-8"), b" ")
    pieces = [struct.pack("<II", len(body), JSON_CHUNK), body]
    for kind, payload in chunks[1:]:
        pieces.append(struct.pack("<II", len(payload), kind))
        pieces.append(payload)
    length = HEADER + sum(len(piece) for piece in pieces)
    return GLB_MAGIC + struct.pack("<II", version, length) + b"".join(pieces)


def gltf(data: bytes, route: str = "") -> bytes:
    """A .gltf file with the mark; unchanged when it already carries it. Its .bin is never touched."""
    document = _document(data)
    if _marked(document["asset"]):
        return data
    _mark_asset(document["asset"], route)
    indented = b"\n" in data[:200]
    text = (json.dumps(document, indent=2, ensure_ascii=False) if indented
            else json.dumps(document, separators=(",", ":"), ensure_ascii=False))
    return text.encode("utf-8") + (b"\n" if data.endswith(b"\n") else b"")


def route_of(data: bytes, suffix: str) -> str:
    """The route recorded in a marked file ("" when absent or unreadable): library | code | photo."""
    try:
        chunks = _chunks(data) if suffix == ".glb" else []
        document = _document(chunks[0][1] if chunks else data)
    except Exception:
        return ""
    extras = document["asset"].get("extras")
    return str(extras.get(ROUTE_KEY, "")) if isinstance(extras, dict) else ""


BY_SUFFIX = {".glb": glb, ".gltf": gltf}
