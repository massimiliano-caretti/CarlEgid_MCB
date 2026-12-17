"""
The catalogue of the installed Quaternius models, for the 3D scene composer: <assets3d dir>/quaternius/index.json.

    python scripts/install/assets3d_index.py [--dir DIR]

fetch_3d_assets.py rebuilds it after every run; this command rebuilds it alone. Only packs that are installed (their
manifest.json carries the archive SHA-256 of the pin in assets3d_manifest.json) and only files that the pin lists
are indexed. The files are read as data: the glTF JSON (a .gltf file, or the JSON chunk of a .glb) and the node
records of a binary FBX, for the animation clip names and, for glTF, an approximate size. Nothing is run.

One entry per model file (.glb, .gltf, .fbx, .obj):
  id            "<pack>/<file stem>" (spaces and other signs as "_"), unique
  pack          the pack's name in assets3d_manifest.json
  name          the stem in words ("Manta ray", "Common tree 1")
  tags          the pack's tags, the words of the stem and a few synonyms (shark -> fish, pug -> dog), sorted
  file          path relative to the quaternius/ folder
  format        glb / gltf / fbx / obj
  animations    clip names as stored, in the file's order (glTF animations; FBX animation stacks, which Blender
                exports name "Armature|Walk"), [] for a static model; an animated model also gets the tag "animated"
  approx_size_m [x, y, z] in Blender axes (Z up), metres, from the accessor bounds of the scene's meshes (glTF only)
  bytes         the file's size
  note          only when the file could not be read (then no animations and no size)

Deterministic: the same installed files give the same bytes (no dates, sorted keys and entries).
Standard library only; the engine is not imported.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODEL_FORMATS = (".glb", ".gltf", ".fbx", ".obj")
MAX_JSON = 64 * 1024 * 1024
MAX_FBX = 256 * 1024 * 1024
GLB_MAGIC, GLB_JSON = 0x46546C67, 0x4E4F534A
FBX_MAGIC = b"Kaydara FBX Binary  \x00"
SYNONYMS = {
    "shark": ("fish",), "manta": ("ray", "fish"), "dolphin": ("marine mammal",), "whale": ("marine mammal",),
    "pug": ("dog", "pet"), "husky": ("dog", "pet"), "shiba": ("dog", "pet"), "cow": ("cattle",), "bull": ("cattle",),
    "zebra": ("wild",), "llama": ("camelid",), "alpaca": ("camelid",),
    "taxi": ("car",), "suv": ("car",), "cop": ("police", "car"),
    "pine": ("tree", "conifer"), "willow": ("tree",), "palm": ("tree",), "birch": ("tree",), "stump": ("tree", "wood"),
    "log": ("wood",), "bush": ("plant",), "grass": ("plant",), "fern": ("plant",), "clover": ("plant",),
    "flower": ("plant",), "cactus": ("plant", "desert"), "corn": ("crop", "plant"),
    "wheat": ("crop", "plant"), "lilypad": ("plant", "water"), "mushroom": ("fungus",), "pebble": ("rock", "stone"),
    "rock": ("stone",), "barn": ("building",), "silo": ("building",), "windmill": ("building",), "coop": ("building",),
    "house": ("building",), "street": ("road",), "sidewalk": ("road",),
}
NOISE = {"standard", "ual", "fbx", "gltf", "glb"}


class ModelReadError(ValueError):
    """A model file could not be read (it is indexed without animations or size)."""


# -- names ------------------------------------------------------------------------------------------------------------

def words(stem: str) -> list[str]:
    """'BirchTree_Autumn_1' -> ['Birch', 'Tree', 'Autumn', '1']; 'SportsCar2' -> ['Sports', 'Car', '2']."""
    spaced = re.sub(r"[_\-\s]+", " ", stem)
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Za-z])(?=[0-9])|(?<=[0-9])(?=[A-Za-z])|(?<=[A-Z])(?=[A-Z][a-z])",
                    " ", spaced)
    return [w for w in spaced.split(" ") if w]


def tags_for(stem: str, pack_tags) -> list[str]:
    found = set(pack_tags)
    for word in words(stem):
        low = word.lower()
        if low.isdigit() or low in NOISE or len(low) < 2:
            continue
        if low.endswith("s") and low[:-1] in SYNONYMS:          # flowers -> flower
            low = low[:-1]
        found.add(low)
        found.update(SYNONYMS.get(low, ()))
    return sorted(found)


def display_name(stem: str) -> str:
    parts = words(stem)
    return " ".join([parts[0]] + [p if p.isdigit() or p.isupper() else p.lower() for p in parts[1:]]) if parts else stem


# -- glTF -------------------------------------------------------------------------------------------------------------

def gltf_document(path: Path) -> dict:
    """The glTF JSON of a .gltf file or of a .glb's first chunk (only that chunk is read)."""
    with path.open("rb") as handle:
        if path.suffix.lower() == ".gltf":
            data = handle.read(MAX_JSON + 1)
        else:
            head = handle.read(20)
            if len(head) < 20:
                raise ModelReadError("GLB too short")
            magic, version, _total, length, kind = struct.unpack("<5I", head)
            if magic != GLB_MAGIC or version != 2 or kind != GLB_JSON:
                raise ModelReadError("not a glTF 2 binary")
            data = handle.read(min(length, MAX_JSON + 1))
            if len(data) != length:
                raise ModelReadError("GLB JSON chunk truncated")
    if len(data) > MAX_JSON:
        raise ModelReadError("glTF JSON too large")
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise ModelReadError(f"glTF JSON unreadable: {error}") from None
    if not isinstance(doc, dict):
        raise ModelReadError("glTF JSON is not an object")
    return doc


def gltf_animations(doc: dict) -> list[str]:
    return [str(anim.get("name") or f"animation_{i}") for i, anim in enumerate(doc.get("animations") or [])
            if isinstance(anim, dict)]


def _quat_rotate(q, v):
    x, y, z, w = q
    tx, ty, tz = 2 * (y * v[2] - z * v[1]), 2 * (z * v[0] - x * v[2]), 2 * (x * v[1] - y * v[0])
    return (v[0] + w * tx + y * tz - z * ty, v[1] + w * ty + z * tx - x * tz, v[2] + w * tz + x * ty - y * tx)


def _node_matrix(node: dict):
    """The node's local transform as a 3x4 row-major matrix."""
    if isinstance(node.get("matrix"), list) and len(node["matrix"]) == 16:
        m = [float(v) for v in node["matrix"]]                   # column-major
        return [[m[0], m[4], m[8], m[12]], [m[1], m[5], m[9], m[13]], [m[2], m[6], m[10], m[14]]]
    t = [float(v) for v in node.get("translation", (0, 0, 0))]
    q = [float(v) for v in node.get("rotation", (0, 0, 0, 1))]
    s = [float(v) for v in node.get("scale", (1, 1, 1))]
    cols = [_quat_rotate(q, axis) for axis in ((s[0], 0, 0), (0, s[1], 0), (0, 0, s[2]))]
    return [[cols[0][r], cols[1][r], cols[2][r], t[r]] for r in range(3)]


def _compose(a, b):
    return [[sum(a[r][k] * b[k][c] for k in range(3)) + (a[r][3] if c == 3 else 0) for c in range(4)]
            for r in range(3)]


def gltf_size_m(doc: dict) -> list[float] | None:
    """World-space bounds of the default scene's meshes (accessor min/max, node transforms), Blender axes, metres."""
    nodes, meshes, accessors = doc.get("nodes") or [], doc.get("meshes") or [], doc.get("accessors") or []
    scenes = doc.get("scenes") or []
    scene = doc.get("scene", 0)
    roots = scenes[scene].get("nodes", []) if isinstance(scene, int) and 0 <= scene < len(scenes) else \
        range(len(nodes))
    low, high = [math.inf] * 3, [-math.inf] * 3
    stack = [(int(i), [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]], 0) for i in roots]
    while stack:
        index, parent, depth = stack.pop()
        if not 0 <= index < len(nodes) or depth > 64:
            continue
        node = nodes[index]
        world = _compose(parent, _node_matrix(node))
        mesh = node.get("mesh")
        if isinstance(mesh, int) and 0 <= mesh < len(meshes):
            for prim in meshes[mesh].get("primitives", []):
                acc = prim.get("attributes", {}).get("POSITION")
                if not isinstance(acc, int) or not 0 <= acc < len(accessors):
                    continue
                lo, hi = accessors[acc].get("min"), accessors[acc].get("max")
                if not (isinstance(lo, list) and isinstance(hi, list) and len(lo) == 3 and len(hi) == 3):
                    continue
                for corner in ((x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])):
                    point = [sum(world[r][k] * corner[k] for k in range(3)) + world[r][3] for r in range(3)]
                    low = [min(a, b) for a, b in zip(low, point)]
                    high = [max(a, b) for a, b in zip(high, point)]
        stack.extend((int(child), world, depth + 1) for child in node.get("children", []) if isinstance(child, int))
    if not all(math.isfinite(v) for v in low + high):
        return None
    dx, dy, dz = (h - lo for h, lo in zip(high, low))
    return [round(dx, 3), round(dz, 3), round(dy, 3)]              # glTF Y-up -> Blender (x, depth, height)


# -- FBX (binary, version 7.x) ----------------------------------------------------------------------------------------

def _fbx_props(data: bytes, pos: int, count: int, end: int) -> tuple[list, int]:
    """Read `count` properties from data[pos:end]; strings are returned, numbers and arrays skipped (None)."""
    out = []
    for _ in range(count):
        if pos >= end:
            raise ModelReadError("FBX property past its node")
        code = data[pos:pos + 1]
        pos += 1
        if code in (b"S", b"R"):
            (length,) = struct.unpack_from("<I", data, pos)
            pos += 4
            out.append(data[pos:pos + length] if code == b"S" else None)
            pos += length
        elif code in (b"Y", b"C", b"I", b"F", b"D", b"L"):
            pos += {b"Y": 2, b"C": 1, b"I": 4, b"F": 4, b"D": 8, b"L": 8}[code]
            out.append(None)
        elif code in (b"f", b"d", b"l", b"i", b"b"):
            _length, _encoding, stored = struct.unpack_from("<III", data, pos)
            pos += 12 + stored
            out.append(None)
        else:
            raise ModelReadError(f"FBX property type {code!r} unknown")
        if pos > end:
            raise ModelReadError("FBX property past its node")
    return out, pos


def _fbx_children(data: bytes, pos: int, end: int, wide: bool):
    """Yield (name, properties, children start, node end) for the node records in data[pos:end]."""
    head = 25 if wide else 13
    while pos + head <= end:
        if wide:
            node_end, count, _plen = struct.unpack_from("<QQQ", data, pos)
        else:
            node_end, count, _plen = struct.unpack_from("<III", data, pos)
        if node_end == 0:                                         # the null record that closes a list
            return
        name_len = data[pos + head - 1]
        name = data[pos + head:pos + head + name_len]
        if not pos < node_end <= end:
            raise ModelReadError("FBX node outside its parent")
        props, after = _fbx_props(data, pos + head + name_len, count, node_end)
        yield name, props, after, node_end
        pos = node_end


def fbx_animations(path: Path) -> list[str]:
    """Names of the FBX animation stacks (binary FBX 7.x), in file order."""
    size = path.stat().st_size
    if size > MAX_FBX:
        raise ModelReadError("FBX too large to index")
    data = path.read_bytes()
    if not data.startswith(FBX_MAGIC) or len(data) < 27:
        if data[:1024].lstrip().startswith((b";", b"FBXHeaderExtension")):
            return [m.decode("utf-8", "replace") for m in
                    re.findall(rb'AnimationStack:\s*\d+,\s*"AnimStack::([^"]*)"', data)]
        raise ModelReadError("not an FBX file")
    (version,) = struct.unpack_from("<I", data, 23)
    wide = version >= 7500
    names = []
    try:
        for name, _props, start, end in _fbx_children(data, 27, len(data), wide):
            if name != b"Objects":
                continue
            for child, props, _start, _end in _fbx_children(data, start, end, wide):
                if child == b"AnimationStack" and len(props) > 1 and isinstance(props[1], bytes):
                    names.append(props[1].split(b"\x00\x01", 1)[0].decode("utf-8", "replace"))
    except struct.error:
        raise ModelReadError("FBX truncated") from None
    return names


# -- the index --------------------------------------------------------------------------------------------------------

def load_pins() -> dict:
    return json.loads((HERE / "assets3d_manifest.json").read_text(encoding="utf-8"))["packs"]


def model_entry(pack_name: str, pack: dict, root: Path, relative: str) -> dict:
    path = root / relative
    stem, suffix = Path(relative).stem, Path(relative).suffix.lower()
    entry = {"id": f"{pack_name}/{re.sub(r'[^A-Za-z0-9_.-]+', '_', stem)}", "pack": pack_name, "name": display_name(stem),
             "tags": tags_for(stem, pack.get("tags", ())), "file": relative, "format": suffix[1:],
             "animations": [], "bytes": path.stat().st_size}
    try:
        if suffix in (".glb", ".gltf"):
            doc = gltf_document(path)
            entry["animations"] = gltf_animations(doc)
            size = gltf_size_m(doc)
            if size:
                entry["approx_size_m"] = size
        elif suffix == ".fbx":
            entry["animations"] = fbx_animations(path)
    except (ModelReadError, OSError, struct.error) as error:
        entry["note"] = f"not read: {error}"
    if entry["animations"]:
        entry["tags"] = sorted(set(entry["tags"]) | {"animated"})
    return entry


def build_index(base: Path, pins: dict | None = None) -> Path:
    """Write <base>/quaternius/index.json from the installed Quaternius packs; returns its path."""
    pins = load_pins() if pins is None else pins
    folder = base / "quaternius"
    packs, models = {}, []
    for name in sorted(pins):
        pack = pins[name]
        target = pack["target"]
        if not target.startswith("quaternius/"):
            continue
        root = base / target
        try:
            installed = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if installed.get("sha256") != pack["sha256"]:
            continue
        sub = target.split("/", 1)[1]
        packs[name] = {"title": pack["title"], "folder": sub, "page": pack["page"], "store": pack["store"],
                       "licence": pack["licence"], "licence_url": pack["licence_url"],
                       "licence_evidence": pack["licence_evidence"], "tags": sorted(pack.get("tags", ()))}
        for pin in sorted(pack["files"].values(), key=lambda p: p["to"]):
            relative = pin["to"]
            path = root / relative
            if Path(relative).suffix.lower() not in MODEL_FORMATS or not path.is_file() or path.is_symlink():
                continue
            entry = model_entry(name, pack, root, relative)
            entry["file"] = f"{sub}/{relative}"
            models.append(entry)
    models.sort(key=lambda e: e["id"])
    seen = set()
    for entry in models:
        if entry["id"] in seen:
            raise ValueError(f"duplicate model id {entry['id']}")
        seen.add(entry["id"])
    index = {"source": "quaternius", "format": 1, "packs": packs, "models": models,
             "note": "CC0 models by Quaternius (https://quaternius.com), installed by scripts/install/fetch_3d_assets.py;"
                     " 'file' is relative to this folder, 'approx_size_m' is [x, y, z] in Blender axes (Z up)."}
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / "index.json"
    tmp = folder / ".index.json.tmp"
    tmp.write_text(json.dumps(index, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, out)
    return out


def _default_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return Path(base) / "carlegid" / "assets3d"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", type=Path, default=None, help="assets folder (default ~/.local/share/carlegid/assets3d)")
    args = parser.parse_args(argv)
    out = build_index(args.dir or _default_dir())
    count = len(json.loads(out.read_text(encoding="utf-8"))["models"])
    print(f"{out}: {count} models")
    return 0


if __name__ == "__main__":
    sys.exit(main())
