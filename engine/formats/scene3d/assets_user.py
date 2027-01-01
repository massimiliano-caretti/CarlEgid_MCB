"""
The person's own 3D library: the assets fetch_3d_asset downloaded (after the person's OK) into
<data_dir>/assets3d_library (assets3d.library_dir), each with its licence, author, source and fidelity. The 3D scene
composer prefers them for the items they are for (asset_pick.py): a realistic horse fetched once stands in for the
low-poly one in every later scene with a horse. Credits for the ones that need attribution: credits_for().

<library>/index.json (written atomically by add(); paths relative to the library folder):
    {"source": "user", "version": 1,
     "assets": {"<source>_<id>": {"type": "model|hdri|texture", "name", "tags": [], "item": "<library key or ''>",
                "query", "source", "page", "author", "author_url", "licence", "licence_url", "attribution": bool,
                "fidelity": "realistic|stylized|unknown", "files": {"glb"|"gltf"|"hdr"|"diffuse"...: path},
                "animations": [], "clip_roles": {"walk": name}, "approx_size_m": [x, y, z], "turn_deg",
                "bytes", "sha256": {path: hex}, "fetched": "YYYY-MM-DD"}}}

    library_dir(settings) -> Path                the folder (created by the first download, never by a lookup)
    load_library(folder) -> Library | None       cached by the index's mtime; None when absent or unreadable
    library.for_item(key, size, seed, name, material, shape) -> (Pick, size) | None
    library.named(name, seed, material) -> (Pick, size) | None     a name the object library does not know
    library.credits_for(ids) -> list[dict]       licence, author, page of each asset, attribution or not
    add(folder, asset_id, entry)                 the index with one more entry (atomic; never loses another)
    clip_roles(names) -> {"walk"|"run"|"idle"|"swim": name}   what each clip of a downloaded model is for
"""

from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.scene3d.assets import SHAPE_TAGS, Pick, _alike, _words, material_fit
from engine.formats.scene3d.library import ITEMS, normalise

USER = "user"
INDEX = "index.json"
DEFAULT_FOLDER = "assets3d_library"
MODEL_FILES = ("glb", "gltf")                # the only model formats the library keeps (no FBX, no .blend)
RANK = {"realistic": 2, "unknown": 1, "stylized": 0}
# a model of a likeness, not of a living thing: never stands in for an animal that should move
STILL_TAGS = frozenset({"statue", "statues", "sculpture", "sculptures", "figurine", "figurines", "toy", "toys",
                        "plush", "ornament", "bust", "carving", "monument", "decoration", "decor"})
# a clip's role by the words of its name (in the five languages' usual English names of rigs)
ROLES = (("swim", r"swim"), ("run", r"run|gallop|canter|sprint"), ("walk", r"walk|trot|stroll"),
         ("idle", r"idle|stand|breath|rest"))
_CACHE: dict[str, tuple[float, "Library | None"]] = {}
_WRITE = threading.Lock()


def library_dir(settings) -> Path:
    """assets3d.library_dir, else <data_dir>/assets3d_library."""
    configured = str(getattr(getattr(settings, "assets3d", None), "library_dir", "") or "")
    if configured:
        return Path(os.path.expanduser(configured))
    return Path(getattr(getattr(settings, "paths", None), "data_dir", "data")) / DEFAULT_FOLDER


def clip_roles(names) -> dict:
    """{role: clip name} for the clips whose names say what they are ("Horse_Walk" -> walk); the first one wins."""
    roles: dict[str, str] = {}
    for name in names or ():
        last = str(name).split("|")[-1].lower()
        for role, pattern in ROLES:
            if role not in roles and re.search(pattern, last):
                roles[role] = str(name)
                break
    return roles


@dataclass
class Library:
    root: Path
    assets: dict
    _rows: list | None = field(default=None, repr=False, compare=False)

    def _models(self) -> list:
        """(id, entry, words of its name, tags and query) of every usable model, sorted by id."""
        if self._rows is None:
            rows = []
            for asset_id in sorted(self.assets):
                entry = self.assets[asset_id]
                files = entry.get("files") if isinstance(entry, dict) else None
                if entry.get("type") != "model" or not isinstance(files, dict):
                    continue
                if not any(isinstance(files.get(kind), str) for kind in MODEL_FILES):
                    continue
                words = _words(entry.get("name", "")) | _words(entry.get("query", ""))
                for tag in entry.get("tags") or ():
                    words |= _words(tag)
                rows.append((asset_id, entry, words))
            self._rows = rows
        return self._rows

    def _pick(self, asset_id: str, entry: dict) -> Pick:
        kind = next(k for k in MODEL_FILES if isinstance(entry["files"].get(k), str))
        extra = {"root": str(self.root), "turn_deg": float(entry.get("turn_deg", 90.0))}
        clips = [str(c) for c in entry.get("animations") or () if isinstance(c, str)]
        if clips:
            extra["clips"] = clips
            roles = entry.get("clip_roles") if isinstance(entry.get("clip_roles"), dict) else clip_roles(clips)
            if roles:
                extra["clip_roles"] = {str(k): str(v) for k, v in sorted(roles.items())}
        return Pick(asset_id, "model", {kind: entry["files"][kind]}, (), USER, extra)

    @staticmethod
    def _extent(entry: dict) -> tuple | None:
        raw = entry.get("approx_size_m")
        if not isinstance(raw, list) or len(raw) != 3 or not all(isinstance(v, (int, float)) and v > 0 for v in raw):
            return None
        extent = tuple(float(v) for v in raw)
        if float(entry.get("turn_deg", 90.0)) % 180 == 90:
            extent = (extent[1], extent[0], extent[2])          # modelled facing -Y (glTF's forward): turned to +X
        return extent

    def _best(self, found: list, seed: int):
        if not found:
            return None
        top = max(RANK.get(str(entry.get("fidelity")), 1) for _id, entry in found)
        best = [(asset_id, entry) for asset_id, entry in found if RANK.get(str(entry.get("fidelity")), 1) == top]
        return best[seed % len(best)]

    def for_item(self, key: str, size, seed: int = 0, name: str = "", material: str = "", shape: str = "",
                 alive: bool = False, still: bool = False):
        """(pick, size) of the downloaded model for a library item (its `item`, or its words holding the item's
        English terms), the realistic ones first; None when the library has none. An animal keeps its item's real
        length (scaled as the name asks) and the model's proportions; anything else its real size when it is alike
        the item's, else the item's box. shape: a shape its name or tags must say (a round table). alive: a living
        animal, which only a model that moves stands in for (animations, and no statue, figurine or toy tag); still: it
        does not move in the scene, so a model with no animation will do (still never a statue, figurine or toy)."""
        item = ITEMS.get(key)
        if item is None or key == "primitive":
            return None
        terms = [_words(term) for term in (item.terms or (key.replace("_", " "),))]
        shaped = SHAPE_TAGS.get(shape, frozenset())
        found = [(asset_id, entry) for asset_id, entry, words in self._models()
                 if (entry.get("item") == key or (not entry.get("item") and any(t and t <= words for t in terms)))
                 and material_fit(material, words) >= 0 and (not shaped or shaped & words)
                 and (not alive or ((entry.get("animations") or still) and not STILL_TAGS & words))]
        chosen = self._best(found, seed)
        if chosen is None:
            return None
        asset_id, entry = chosen
        factor = max(size) / max(item.size)
        extent = self._extent(entry)
        if extent is None:
            real = tuple(size)
        elif item.group == "animal":
            length = item.size[0] * factor
            real = tuple(v * length / extent[0] for v in extent)
        elif _alike(extent, item.size):
            real = tuple(v * factor for v in extent)
        else:
            real = tuple(size)
        return self._pick(asset_id, entry), tuple(round(v, 4) for v in real)

    def named(self, name: str, seed: int = 0, material: str = ""):
        """(pick, size) for a name the object library does not know: a downloaded model with no item whose name,
        tags or search words hold every word of the name (or the name holds all of its query's words)."""
        wanted = _words(normalise(name))
        if not wanted:
            return None
        found = []
        for asset_id, entry, words in self._models():
            if entry.get("item") or material_fit(material, words) < 0:
                continue
            query = _words(entry.get("query", ""))
            if wanted <= words or (query and query <= wanted):
                found.append((asset_id, entry))
        chosen = self._best(found, seed)
        if chosen is None:
            return None
        asset_id, entry = chosen
        extent = self._extent(entry)
        return self._pick(asset_id, entry), (tuple(round(v, 4) for v in extent) if extent else ())

    def credits_for(self, ids) -> list[dict]:
        """The provenance of each library asset among ids (other ids skipped), in the order given, each once."""
        out, seen = [], set()
        for asset_id in ids:
            entry = self.assets.get(asset_id)
            if not isinstance(entry, dict) or asset_id in seen:
                continue
            seen.add(asset_id)
            out.append({"id": asset_id, "name": str(entry.get("name") or asset_id),
                        "author": str(entry.get("author") or "unknown author"),
                        "author_url": str(entry.get("author_url") or ""), "source": str(entry.get("source") or ""),
                        "page": str(entry.get("page") or ""), "licence": str(entry.get("licence") or ""),
                        "licence_url": str(entry.get("licence_url") or ""),
                        "attribution": bool(entry.get("attribution"))})
        return out


def load_library(folder: str | os.PathLike | None) -> Library | None:
    """The library under folder; None when it has no index or the index is unreadable (cached by mtime)."""
    if not folder:
        return None
    root = Path(os.path.expanduser(str(folder)))
    path = root / INDEX
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return None
    cached = _CACHE.get(str(path))
    if cached and cached[0] == stamp:
        return cached[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    ok = isinstance(data, dict) and data.get("source") == USER and isinstance(data.get("assets"), dict)
    library = Library(root, {k: v for k, v in data["assets"].items() if isinstance(v, dict)}) if ok else None
    _CACHE[str(path)] = (stamp, library)
    return library


def add(folder: Path, asset_id: str, entry: dict) -> Path:
    """Writes the index with `entry` under `asset_id` (replacing an older one of that id), atomically."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / INDEX
    with _WRITE:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        assets = data.get("assets") if isinstance(data, dict) and isinstance(data.get("assets"), dict) else {}
        assets[asset_id] = entry
        text = json.dumps({"source": USER, "version": 1, "assets": dict(sorted(assets.items()))}, indent=1,
                          sort_keys=True, ensure_ascii=False)
        temporary = path.with_name(f".{INDEX}.{os.getpid()}.tmp")
        temporary.write_text(text + "\n", encoding="utf-8")
        os.replace(temporary, path)
    return path
