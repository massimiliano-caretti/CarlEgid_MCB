"""
The catalogue of the installed Quaternius models (scripts/install/assets3d_index.py, docs/SCENE3D.md), offline: tiny
synthetic GLB, glTF and binary FBX files stand in for the real packs.
  - a GLB's animation names come from its JSON chunk only; its size from the accessor bounds through the node
    transforms, in Blender axes (Z up);
  - a binary FBX's animation stacks are read from its node records (7.4 and 7.5 layouts), arrays skipped;
  - a damaged file is indexed with a note, never a crash;
  - the index lists only installed Quaternius packs whose manifest matches the pin, only pinned model files, with
    unique ids, tags from the pack and the name, and is the same bytes on a second build;
  - fetch_3d_assets.py rebuilds it after an install and alone with --index-only.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import struct
import zipfile
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[2]
INSTALL = PROJECT / "scripts" / "install"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", INSTALL / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _glb(doc: dict, binary: bytes = b"") -> bytes:
    text = json.dumps(doc).encode()
    text += b" " * (-len(text) % 4)
    chunks = struct.pack("<II", len(text), 0x4E4F534A) + text
    if binary:
        binary += b"\0" * (-len(binary) % 4)
        chunks += struct.pack("<II", len(binary), 0x004E4942) + binary
    return struct.pack("<III", 0x46546C67, 2, 12 + len(chunks)) + chunks


def _fish_doc() -> dict:
    """A 2 x 1 x 0.5 (glTF x, y, z) box mesh under a root scaled 0.5 and turned 90 degrees about glTF Y."""
    half = math.sqrt(0.5)
    return {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
            "nodes": [{"name": "Root", "scale": [0.5, 0.5, 0.5], "rotation": [0, half, 0, half], "children": [1]},
                      {"name": "Body", "mesh": 0, "translation": [0, 4, 0]}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
            "accessors": [{"componentType": 5126, "count": 8, "type": "VEC3", "min": [-1, 0, -0.25],
                           "max": [1, 1, 0.25]}],
            "animations": [{"name": "Swim", "channels": [], "samplers": []}, {"channels": [], "samplers": []}]}


def _fbx_node(name: bytes, props: list, children: list, start: int, wide: bool) -> bytes:
    """One binary FBX node record (with its children) placed at offset `start`."""
    blob = b""
    for prop in props:
        if isinstance(prop, bytes):
            blob += b"S" + struct.pack("<I", len(prop)) + prop
        elif isinstance(prop, int):
            blob += b"L" + struct.pack("<q", prop)
        elif isinstance(prop, float):
            blob += b"D" + struct.pack("<d", prop)
        else:                                                     # a double array, stored raw
            raw = struct.pack(f"<{len(prop)}d", *prop)
            blob += b"d" + struct.pack("<III", len(prop), 0, len(raw)) + raw
    head = 25 if wide else 13
    pos = start + head + len(name) + len(blob)
    body = b""
    for child in children:
        record = _fbx_node(*child, start=pos + len(body), wide=wide)
        body += record
    if children:
        body += b"\0" * head
    end = pos + len(body)
    fmt = "<QQQ" if wide else "<III"
    return struct.pack(fmt, end, len(props), len(blob)) + bytes([len(name)]) + name + blob + body


def _fbx(stacks: list[str], version: int = 7400) -> bytes:
    wide = version >= 7500
    data = b"Kaydara FBX Binary  \x00\x1a\x00" + struct.pack("<I", version)
    objects = [(b"Geometry", [1, b"Body\x00\x01Geometry", b"Mesh"], [(b"Vertices", [[0.0, 1.0, 2.0]], [])]),
               (b"Model", [2, b"Body\x00\x01Model", b"Mesh"], [])]
    objects += [(b"AnimationStack", [10 + i, name.encode() + b"\x00\x01AnimStack", b""], [])
                for i, name in enumerate(stacks)]
    for name, props, children in [(b"FBXHeaderExtension", [], [(b"FBXVersion", [version], [])]),
                                  (b"Objects", [], objects), (b"Connections", [], [])]:
        data += _fbx_node(name, props, children, len(data), wide)
    return data + b"\0" * (25 if wide else 13) + b"\0" * 16


def test_words_names_and_tags():
    index = _load("assets3d_index")
    assert index.words("BirchTree_Autumn_1") == ["Birch", "Tree", "Autumn", "1"]
    assert index.words("SportsCar2") == ["Sports", "Car", "2"]
    assert index.display_name("Manta ray") == "Manta ray" and index.display_name("SUV") == "SUV"
    assert index.display_name("CommonTree_1") == "Common tree 1"
    assert index.tags_for("Shark", ["sea"]) == ["fish", "sea", "shark"]
    assert index.tags_for("Pug", []) == ["dog", "pet", "pug"]
    assert index.tags_for("Flowers_2", []) == ["flower", "plant"]


def test_glb_animations_and_size(tmp_path):
    index = _load("assets3d_index")
    path = tmp_path / "Fish.glb"
    path.write_bytes(_glb(_fish_doc(), b"\0" * 96))
    doc = index.gltf_document(path)
    assert index.gltf_animations(doc) == ["Swim", "animation_1"]
    # the box is 2 (x) by 1 (y, up) by 0.5 (z); scaled 0.5 and turned about Y: x 0.25, z 1.0, up 0.5
    assert index.gltf_size_m(doc) == [0.25, 1.0, 0.5]


def test_gltf_file_and_matrix(tmp_path):
    index = _load("assets3d_index")
    doc = _fish_doc()
    doc["nodes"][0] = {"matrix": [2, 0, 0, 0, 0, 2, 0, 0, 0, 0, 2, 0, 5, 5, 5, 1], "children": [1]}
    path = tmp_path / "Fish.gltf"
    path.write_text(json.dumps(doc))
    assert index.gltf_size_m(index.gltf_document(path)) == [4.0, 1.0, 2.0]


@pytest.mark.parametrize("version", [7400, 7500])
def test_fbx_animation_stacks(tmp_path, version):
    index = _load("assets3d_index")
    path = tmp_path / "Cow.fbx"
    path.write_bytes(_fbx(["Armature|Walk", "Armature|Idle"], version))
    assert index.fbx_animations(path) == ["Armature|Walk", "Armature|Idle"]
    path.write_bytes(_fbx([], version))
    assert index.fbx_animations(path) == []


@pytest.mark.parametrize("damage", ["glb_magic", "glb_cut", "glb_json", "fbx_cut", "fbx_bad_type", "fbx_magic"])
def test_damaged_files_are_noted_not_fatal(tmp_path, damage):
    index = _load("assets3d_index")
    if damage.startswith("glb"):
        data = _glb(_fish_doc())
        data = {"glb_magic": b"XXXX" + data[4:], "glb_cut": data[:40],
                "glb_json": data[:20] + b"!" + data[21:]}[damage]
        name = "Thing.glb"
    else:
        data = _fbx(["Armature|Swim"])
        first_prop = data.index(b"Geometry") + len(b"Geometry")              # the type code of its first property
        data = {"fbx_cut": data[:120], "fbx_bad_type": data[:first_prop] + b"Z" + data[first_prop + 1:],
                "fbx_magic": b"not an fbx at all" + data[17:]}[damage]
        name = "Thing.fbx"
    (tmp_path / name).write_bytes(data)
    entry = index.model_entry("pack", {"tags": ["x"]}, tmp_path, name)
    assert entry["animations"] == [] and "approx_size_m" not in entry
    assert entry["note"].startswith("not read")


def _install_fake(tmp_path, fetch, name="quaternius_fake", target="quaternius/fake"):
    members = {"Fake/glTF/Fish.glb": _glb(_fish_doc()), "Fake/FBX/Cow.fbx": _fbx(["Armature|Walk"]),
               "Fake/FBX/Manta ray.fbx": _fbx([]), "Fake/License.txt": b"CC0 1.0 Universal"}
    archive = tmp_path / f"{name}.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for member, data in members.items():
            zf.writestr(member, data)
    data = archive.read_bytes()
    pack = {"title": "Fake pack", "page": "https://example.invalid/p", "store": "https://quaternius.itch.io/fake",
            "upload_id": 1, "upload_name": "fake.zip", "licence": "CC0 1.0", "licence_url": "https://x.invalid",
            "licence_evidence": "test", "tags": ["sea", "animal"], "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data), "target": target,
            "files": {m: {"to": m.split("/", 1)[1], "size": len(d), "sha256": hashlib.sha256(d).hexdigest()}
                      for m, d in members.items()}}
    return pack, archive


def test_build_index_lists_installed_pinned_models(tmp_path):
    fetch, index = _load("fetch_3d_assets"), _load("assets3d_index")
    base = tmp_path / "assets"
    pack, archive = _install_fake(tmp_path, fetch)
    other, other_archive = _install_fake(tmp_path, fetch, "polyfake", "elsewhere/fake")
    absent, _ = _install_fake(tmp_path, fetch, "quaternius_absent", "quaternius/absent")
    fetch.install("quaternius_fake", pack, base, archive, log=lambda *_: None)
    fetch.install("polyfake", other, base, other_archive, log=lambda *_: None)
    (base / "quaternius" / "fake" / "glTF" / "Extra.glb").write_bytes(_glb(_fish_doc()))    # not pinned
    pins = {"quaternius_fake": pack, "polyfake": other, "quaternius_absent": absent}
    out = index.build_index(base, pins)
    first = out.read_bytes()
    data = json.loads(first)
    assert list(data["packs"]) == ["quaternius_fake"]
    assert data["packs"]["quaternius_fake"]["licence"] == "CC0 1.0"
    ids = [m["id"] for m in data["models"]]
    assert ids == ["quaternius_fake/Cow", "quaternius_fake/Fish", "quaternius_fake/Manta_ray"]
    cow, fish, manta = data["models"]
    assert cow["file"] == "fake/FBX/Cow.fbx" and cow["format"] == "fbx" and cow["animations"] == ["Armature|Walk"]
    assert "animated" in cow["tags"] and "cattle" in cow["tags"] and "approx_size_m" not in cow
    assert fish["animations"] == ["Swim", "animation_1"] and fish["approx_size_m"] == [0.25, 1.0, 0.5]
    assert fish["tags"] == ["animal", "animated", "fish", "sea"] and fish["bytes"] > 0
    assert manta["name"] == "Manta ray" and manta["animations"] == [] and "fish" in manta["tags"]
    assert index.build_index(base, pins).read_bytes() == first                 # deterministic
    # a pack whose installed manifest no longer matches the pin drops out
    pack["sha256"] = "0" * 64
    assert json.loads(index.build_index(base, pins).read_text())["models"] == []


def test_installer_rebuilds_the_index(tmp_path, monkeypatch, capsys):
    fetch = _load("fetch_3d_assets")
    pack, archive = _install_fake(tmp_path, fetch)
    monkeypatch.setattr(fetch, "load_packs", lambda path=None: {"quaternius_fake": pack})
    base = tmp_path / "assets"
    assert fetch.main(["--dir", str(base), "--from-file", str(archive), "--pack", "quaternius_fake"]) == 0
    manifest = json.loads((base / "quaternius" / "fake" / "manifest.json").read_text())
    assert manifest["tags"] == ["sea", "animal"]
    index_path = base / "quaternius" / "index.json"
    assert len(json.loads(index_path.read_text())["models"]) == 3
    index_path.unlink()
    assert fetch.main(["--dir", str(base), "--index-only"]) == 0
    assert index_path.is_file() and "3 models" in capsys.readouterr().out
