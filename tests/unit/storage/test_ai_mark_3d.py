"""
The "AI-generated" mark of the 3D meshes (engine/storage/ai_mark_3d.py, TODO_LIST OBJ-2): a GLB and a .gltf get it,
the geometry chunk stays byte-identical, the exporter's own name is kept, a second mark changes nothing, the header's
length stays right, and a file that is not a glTF is refused instead of being guessed at.
"""

from __future__ import annotations

import json
import struct

import pytest

from engine.storage import ai_mark
from engine.storage import ai_mark_3d as meshes
from engine.storage.ai_mark_formats import DIGITAL_SOURCE_TYPE, TEXT, NotSupported

GENERATOR = "Khronos glTF Blender I/O v5.3.43"
BIN = bytes(range(256)) * 3              # stands in for the geometry: it must come back byte for byte


def _document(generator: str = GENERATOR, **asset) -> dict:
    return {"asset": {"version": "2.0", "generator": generator, **asset},
            "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}]}


def _glb(document: dict | None = None, binary: bytes | None = BIN) -> bytes:
    """A GLB built by hand, so the test does not need Blender."""
    body = json.dumps(document if document is not None else _document(), separators=(",", ":")).encode("utf-8")
    body += b" " * ((-len(body)) % 4)
    chunks = struct.pack("<II", len(body), meshes.JSON_CHUNK) + body
    if binary is not None:
        padded = binary + b"\0" * ((-len(binary)) % 4)
        chunks += struct.pack("<II", len(padded), meshes.BIN_CHUNK) + padded
    return meshes.GLB_MAGIC + struct.pack("<II", 2, meshes.HEADER + len(chunks)) + chunks


def _json_of(data: bytes) -> dict:
    return json.loads(meshes._chunks(data)[0][1])


def _length_is_right(data: bytes) -> bool:
    return struct.unpack_from("<I", data, 8)[0] == len(data)


# ----- GLB -----------------------------------------------------------------------------------------------------------

def test_glb_carries_the_mark_and_keeps_the_exporter():
    marked = meshes.glb(_glb())
    asset = _json_of(marked)["asset"]
    assert asset["extras"][meshes.SOURCE_KEY] == DIGITAL_SOURCE_TYPE
    assert asset["extras"][meshes.COMMENT_KEY] == TEXT
    assert asset["generator"].startswith(GENERATOR) and meshes.GENERATOR_MARK in asset["generator"]


def test_glb_keeps_the_geometry_byte_for_byte():
    marked = meshes.glb(_glb())
    kind, payload = meshes._chunks(marked)[1]
    assert kind == meshes.BIN_CHUNK
    assert payload == BIN + b"\0" * ((-len(BIN)) % 4)


def test_glb_header_length_follows_the_longer_json():
    original = _glb()
    marked = meshes.glb(original)
    assert len(marked) > len(original)
    assert _length_is_right(marked)
    assert all(len(payload) % 4 == 0 for _, payload in meshes._chunks(marked))


def test_glb_mark_is_idempotent():
    once = meshes.glb(_glb())
    assert meshes.glb(once) == once


def test_glb_keeps_extras_already_there():
    marked = meshes.glb(_glb(_document(extras={"mine": 1})))
    extras = _json_of(marked)["asset"]["extras"]
    assert extras["mine"] == 1 and extras[meshes.SOURCE_KEY] == DIGITAL_SOURCE_TYPE


def test_glb_without_a_binary_chunk_is_marked_too():
    marked = meshes.glb(_glb(binary=None))
    assert _json_of(marked)["asset"]["extras"][meshes.SOURCE_KEY] == DIGITAL_SOURCE_TYPE
    assert _length_is_right(marked) and len(meshes._chunks(marked)) == 1


def test_glb_keeps_a_chunk_an_extension_added():
    original = _glb()
    extra = struct.pack("<II", 4, 0x4F4F4F4F) + b"abcd"
    grown = (meshes.GLB_MAGIC + struct.pack("<II", 2, len(original) + len(extra))
             + original[meshes.HEADER:] + extra)
    marked = meshes.glb(grown)
    assert [kind for kind, _ in meshes._chunks(marked)][-1] == 0x4F4F4F4F
    assert _length_is_right(marked)


def test_glb_records_the_route_when_the_caller_gives_one():
    marked = meshes.glb(_glb(), route="photo")
    assert _json_of(marked)["asset"]["extras"][meshes.ROUTE_KEY] == "photo"
    assert meshes.route_of(marked, ".glb") == "photo"


def test_glb_without_a_route_records_none():
    marked = meshes.glb(_glb())
    assert meshes.ROUTE_KEY not in _json_of(marked)["asset"]["extras"]
    assert meshes.route_of(marked, ".glb") == ""


@pytest.mark.parametrize("data, why", [
    (b"not a gltf at all", "not a GLB"),
    (meshes.GLB_MAGIC + struct.pack("<II", 1, 12), "version 1"),
    (meshes.GLB_MAGIC + struct.pack("<II", 2, 20) + struct.pack("<II", 4, meshes.BIN_CHUNK) + b"abcd", "JSON not first"),
    (_glb({"scenes": []}), "no asset"),
])
def test_glb_refuses_what_it_cannot_mark(data, why):
    with pytest.raises(NotSupported):
        meshes.glb(data)


def test_glb_refuses_a_chunk_longer_than_the_file():
    broken = meshes.GLB_MAGIC + struct.pack("<II", 2, 24) + struct.pack("<II", 9999, meshes.JSON_CHUNK) + b"{}  "
    with pytest.raises(NotSupported):
        meshes.glb(broken)


# ----- .gltf ---------------------------------------------------------------------------------------------------------

def test_gltf_carries_the_mark_and_keeps_its_shape():
    indented = (json.dumps(_document(), indent=2) + "\n").encode("utf-8")
    marked = meshes.gltf(indented)
    assert marked.endswith(b"\n") and b"\n  " in marked                  # still indented
    assert json.loads(marked)["asset"]["extras"][meshes.SOURCE_KEY] == DIGITAL_SOURCE_TYPE


def test_gltf_compact_stays_compact_and_is_idempotent():
    compact = json.dumps(_document(), separators=(",", ":")).encode("utf-8")
    marked = meshes.gltf(compact)
    assert b"\n" not in marked
    assert meshes.gltf(marked) == marked


def test_gltf_refuses_what_is_not_one():
    with pytest.raises(NotSupported):
        meshes.gltf(b"[1, 2, 3]")


# ----- through the dispatcher ----------------------------------------------------------------------------------------

def test_mark_writes_the_glb_in_place_atomically(tmp_path):
    path = tmp_path / "scene.glb"
    path.write_bytes(_glb())
    assert ai_mark.mark(path) is True
    assert _json_of(path.read_bytes())["asset"]["extras"][meshes.SOURCE_KEY] == DIGITAL_SOURCE_TYPE
    assert list(tmp_path.iterdir()) == [path]                            # no temporary left behind


def test_mark_knows_both_3d_suffixes():
    assert {".glb", ".gltf"} <= ai_mark.SUFFIXES
    assert ai_mark._writer(".glb") is meshes.glb and ai_mark._writer(".gltf") is meshes.gltf


def test_mark_never_fails_a_generation_on_a_broken_file(tmp_path, caplog):
    path = tmp_path / "broken.glb"
    path.write_bytes(b"not a GLB")
    assert ai_mark.mark(path) is False                                   # logged, never raised
    assert path.read_bytes() == b"not a GLB"                             # and left exactly as it was


def test_mark_bytes_marks_a_glb_in_memory():
    out = ai_mark.mark_bytes(_glb(), ".glb")
    assert _json_of(out)["asset"]["extras"][meshes.SOURCE_KEY] == DIGITAL_SOURCE_TYPE


# ----- the route through the whole marking path ----------------------------------------------------------------------

def test_mark_records_the_route_a_caller_gives(tmp_path):
    path = tmp_path / "scene.glb"
    path.write_bytes(_glb())
    assert ai_mark.mark(path, "library") is True
    assert meshes.route_of(path.read_bytes(), ".glb") == "library"


def test_mark_files_passes_the_route_down(tmp_path):
    path = tmp_path / "from_a_photo.glb"
    path.write_bytes(_glb())
    ai_mark.mark_files([path], None, owner=False, route="photo")
    assert meshes.route_of(path.read_bytes(), ".glb") == "photo"


def test_an_unknown_route_marks_nothing_and_never_raises(tmp_path):
    path = tmp_path / "scene.glb"
    original = _glb()
    path.write_bytes(original)
    assert ai_mark.mark(path, "invented") is False       # logged, the generation goes on
    assert path.read_bytes() == original


def test_the_route_does_not_reach_a_sound_file(tmp_path):
    """route is for meshes only: a writer that does not take one is called as before."""
    path = tmp_path / "a.wav"
    path.write_bytes(b"not a wav either")
    assert ai_mark.mark(path, "library") is False        # no TypeError from the audio writer
