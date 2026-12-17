"""
Installed CC0 assets the 3D scene composer may use instead of its procedural builders: the lookup layer
"procedural builder | installed asset". Nothing here downloads: the packs are fetched by the owner's scripts into
scene3d.assets_dir (scripts/install/), and the Blender sandbox reads that folder read-only.

Poly Haven (<assets_dir>/polyhaven/index.json, written by scripts/install/fetch_polyhaven.py; only verified assets
are listed):
    {"source": "polyhaven", "licence": "CC0 1.0 Universal", "resolution": "1k",
     "assets": {"<id>": {"type": "model|hdri|texture", "name", "categories": [], "tags": [], "dimensions_m": [x,y,z],
                         "files": {"gltf": "models/<id>/<id>_1k.gltf"} | {"hdr": "hdris/<id>.hdr"} |
                                  {"diffuse", "normal", "rough", "ao", "displacement"}}}}
Paths are relative to the polyhaven folder. Without the index (not installed, unreadable, not CC0) every lookup
returns None and the scene is made exactly as without assets. The Quaternius packs (animated animals, nature, cars,
buildings) have their own index and lookup in assets_quaternius.py.

    index = load_index(assets_dir)            cached by the file's mtime; None when absent
    index.model(terms, seed) -> Pick          an object model matching one of the English terms (and the shape and
                                              the material asked: SHAPE_TAGS, MATERIAL_TAGS)
    index.hdri(light, setting, seed) -> Pick  a sky / lighting environment for the light and the setting
    index.texture(surface, seed) -> Pick      a PBR texture set for a surface (floor, wall, table top, road...)
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

POLYHAVEN = "polyhaven"
INDEX = "index.json"
_CACHE: dict[str, tuple[float, "Index | None"]] = {}

# light (spec.LIGHTS) -> HDRI tags, best first; a pick must carry one of them
HDRI_TAGS = {
    "sun": ("sunny", "clear", "midday", "skies"), "morning": ("morning", "sunrise", "sunrise-sunset"),
    "noon": ("midday", "sunny", "clear"), "afternoon": ("afternoon", "sunny", "clear"),
    "sunset": ("sunset", "sunrise-sunset", "dusk"), "overcast": ("overcast", "cloudy"),
    "night": ("night",), "studio": ("studio",), "window": ("indoor",), "lamp": ("indoor", "night"),
}
# a sky with contrast shapes the land (low-contrast skies light everything flat): score added by its tag
HDRI_CONTRAST = {"high contrast": 4, "medium contrast": 2}
# setting -> HDRI tags that suit it (preferred, not required)
SETTING_TAGS = {"meadow": ("nature", "field", "outdoor", "rural"), "road": ("road", "rural", "field", "outdoor"),
                "street": ("urban", "city", "street"), "beach": ("sea", "beach", "coast"), "studio": ("studio",),
                "room": ("indoor",)}
# landscapes build their own ground and mountains: a sky with nothing on the horizon (required when one suits the light)
SETTING_NEEDS = {kind: "pure skies" for kind in ("forest", "lake", "mountains", "hills", "river")}
# surface -> texture tags (one must match), best first
SURFACE_TAGS = {
    "floor_wood": ("wood floor", "floor wood", "planks", "parquet", "wood"),
    "wall": ("plaster", "painted plaster", "wall"),
    "wood": ("wood", "planks"), "stone": ("rock", "stone"), "fabric": ("fabric", "cloth"),
    "metal": ("metal",), "road": ("asphalt", "road"), "pavement": ("pavement", "cobblestone", "paving", "tiles"),
    "brick": ("brick",), "grass_ground": ("grass", "forest ground", "ground"), "sand": ("sand",),
}


# a shape a name asks for (library.shape_of) -> the words an asset's name or tags must hold for it
SHAPE_TAGS = {"round": frozenset({"round", "circle", "circular"}), "square": frozenset({"square"}),
              "long": frozenset({"long", "rectangular"}), "oval": frozenset({"oval"})}
# a material asked for (library.MATERIALS) -> the words an asset's name or tags must hold for it: a "round wooden
# table" is never the marble coffee table, a "metal chair" never a wooden one
MATERIAL_TAGS = {
    "wood": frozenset({"wood", "wooden", "oak", "walnut", "pine", "timber", "plywood", "bamboo", "teak", "mahogany"}),
    "stone": frozenset({"stone", "marble", "granite", "rock", "concrete", "slate"}),
    "metal": frozenset({"metal", "metallic", "steel", "iron", "chrome", "aluminium", "aluminum", "brass", "copper"}),
    "glass": frozenset({"glass"}), "plastic": frozenset({"plastic"}), "rubber": frozenset({"rubber"}),
    "fabric": frozenset({"fabric", "cloth", "leather", "velvet", "upholstered", "textile"}),
    "ceramic": frozenset({"ceramic", "porcelain", "terracotta", "clay"}), "paper": frozenset({"paper", "cardboard"}),
}


def material_fit(material: str, words: set[str]) -> int:
    """How well an asset's words suit a material asked: -1 never (it does not say it), 1 it says it among others
    (a marble top on metal legs), 2 it says only that one; 0 when no material is asked (or one with no words)."""
    wanted = MATERIAL_TAGS.get(material)
    if not material or not wanted:
        return 0
    if not wanted & words:
        return -1
    others = set().union(*(tags for name, tags in MATERIAL_TAGS.items() if name != material))
    return 1 if (others - wanted) & words else 2


@dataclass(frozen=True)
class Pick:
    """
    One asset chosen: its id, kind, files (relative to the pack folder), real size (models, may be empty) and what
    else the Blender side needs to show it (extra: a turn, clips, a tint; assets_quaternius.py).
    """

    id: str
    kind: str
    files: dict = field(default_factory=dict)
    dims: tuple = ()
    pack: str = POLYHAVEN
    extra: dict = field(default_factory=dict)

    def as_plan(self) -> dict:
        """JSON-safe form for the plan (the Blender side joins the files to <assets_dir>/<pack>/)."""
        data = {"pack": self.pack, "id": self.id, "kind": self.kind, "files": dict(sorted(self.files.items()))}
        if self.dims:
            data["dims"] = [round(float(v), 4) for v in self.dims]
        data.update(self.extra)
        return data


def _alike(dims, size) -> bool:
    """Whether a model of dims (x, y, z m) can stand for an object of this size: its height and its two ground
    sides (longer to longer) each between 0.4 and 2 times the object's (a tree lying 12 m long is not a 5 m tree)."""
    ground_a, ground_b = sorted(dims[:2]), sorted(size[:2])
    pairs = list(zip(ground_a, ground_b)) + [(dims[2], size[2])]
    return all(b > 0 and 0.4 <= a / b <= 2.0 for a, b in pairs)


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", str(text).lower().replace("_", " ").replace("-", " ")))


@dataclass
class Index:
    root: Path
    assets: dict
    _table: dict | None = field(default=None, repr=False, compare=False)

    def _of(self, kind: str):
        """(id, asset, words of id and name, words of tags and categories) of every usable asset of a kind, sorted
        by id; worked out once per index (2400 assets: a scene's lookups then take a few milliseconds)."""
        if self._table is None:
            table: dict[str, list] = {}
            for asset_id in sorted(self.assets):
                asset = self.assets[asset_id]
                if isinstance(asset, dict) and isinstance(asset.get("files"), dict):
                    named, tagged = self._haystack(asset_id, asset)
                    table.setdefault(str(asset.get("type")), []).append((asset_id, asset, named, tagged))
            self._table = table
        return self._table.get(kind, [])

    @staticmethod
    def _haystack(asset_id: str, asset: dict) -> tuple[set[str], set[str]]:
        """(words of the id and name, words of the tags and categories)."""
        named = _words(asset_id) | _words(asset.get("name", ""))
        tagged = set()
        for value in list(asset.get("tags") or []) + list(asset.get("categories") or []):
            tagged |= _words(value)
        return named, tagged

    @staticmethod
    def _choose(scored: list[tuple[int, str, dict]], seed: int):
        if not scored:
            return None
        top = max(score for score, _id, _a in scored)
        best = [(asset_id, asset) for score, asset_id, asset in scored if score == top]
        return best[seed % len(best)]

    def model(self, terms, seed: int = 0, named_only: bool = False, near=None, shape: str = "",
              material: str = "") -> Pick | None:
        """
        A model whose name or tags hold every word of one term (a name match beats a tag match). named_only: the
        name must hold it. near: a real size (x, y, z m) the model must be alike (_alike). shape: a shape the name
        or tags must say (SHAPE_TAGS: a round table is never a rectangular one). material: a material asked for
        that the name or tags must say (MATERIAL_TAGS), the model made of it alone first.
        """
        scored = []
        wanted = SHAPE_TAGS.get(shape, frozenset())
        for asset_id, asset, named, tagged in self._of("model"):
            gltf = asset["files"].get("gltf")
            if not isinstance(gltf, str) or not gltf:
                continue
            if wanted and not wanted & (named | tagged):
                continue
            made_of = material_fit(material, named | tagged)
            if made_of < 0:
                continue
            dims = [float(v) for v in asset.get("dimensions_m") or () if isinstance(v, (int, float))]
            if near and len(dims) == 3 and not _alike(dims, near):
                continue
            score = 0
            for rank, term in enumerate(terms):
                words = _words(term)
                if not words:
                    continue
                base = 100 - 10 * rank + 5 * len(words)
                if words <= named:
                    score = max(score, base + 20)
                elif not named_only and words <= (named | tagged):
                    score = max(score, base)
            if score:
                scored.append((score + 3 * made_of, asset_id, asset))
        chosen = self._choose(scored, seed)
        if chosen is None:
            return None
        asset_id, asset = chosen
        dims = tuple(float(v) for v in asset.get("dimensions_m") or () if isinstance(v, (int, float)))
        return Pick(asset_id, "model", {"gltf": asset["files"]["gltf"]}, dims if len(dims) == 3 else ())

    def hdri(self, light: str, setting: str = "", seed: int = 0) -> Pick | None:
        wanted = HDRI_TAGS.get(light, ())
        suits = SETTING_TAGS.get(setting, ())
        scored = []
        for asset_id, asset, named, tagged in self._of("hdri"):
            words = named | tagged
            hits = [rank for rank, tag in enumerate(wanted) if _words(tag) <= words]
            hdr = (asset.get("files") or {}).get("hdr")
            if not hits or not isinstance(hdr, str):
                continue
            if light not in ("night", "lamp") and "night" in words:
                continue                                    # a night sky never stands in for a day light
            score = 100 - 10 * min(hits) + sum(5 for tag in suits if _words(tag) <= words)
            score += 5 * (_words(wanted[0]) <= named)          # the light in its name: a sunset, not a dawn
            score += max((v for k, v in HDRI_CONTRAST.items() if _words(k) <= words), default=0)
            scored.append((score, asset_id, asset, words))
        need = _words(SETTING_NEEDS.get(setting, ""))
        scored = [s[:3] for s in scored if need and need <= s[3]] or [s[:3] for s in scored]
        chosen = self._choose(scored, seed)
        return None if chosen is None else Pick(chosen[0], "hdri", {"hdr": chosen[1]["files"]["hdr"]})

    def texture(self, surface: str, seed: int = 0) -> Pick | None:
        wanted = SURFACE_TAGS.get(surface, ())
        scored = []
        for asset_id, asset, named, tagged in self._of("texture"):
            files = {k: v for k, v in (asset.get("files") or {}).items()
                     if k in ("diffuse", "normal", "rough", "ao", "displacement") and isinstance(v, str)}
            if "diffuse" not in files:
                continue
            for rank, tag in enumerate(wanted):
                words = _words(tag)
                if words <= named:
                    scored.append((100 - 10 * rank + 5, asset_id, {"files": files}))
                    break
                if words <= (named | tagged):
                    scored.append((100 - 10 * rank, asset_id, {"files": files}))
                    break
        chosen = self._choose(scored, seed)
        return None if chosen is None else Pick(chosen[0], "texture", chosen[1]["files"])


def load_index(assets_dir: str | os.PathLike | None) -> Index | None:
    """The Poly Haven index under assets_dir, None when it is missing, unreadable or not CC0 (cached by mtime)."""
    if not assets_dir:
        return None
    root = Path(os.path.expanduser(str(assets_dir))) / POLYHAVEN
    path = root / INDEX
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return None
    cached = _CACHE.get(str(path))
    if cached and cached[0] == stamp:
        return cached[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    ok = isinstance(data, dict) and "CC0" in str(data.get("licence", "")) and isinstance(data.get("assets"), dict)
    index = Index(root, data["assets"]) if ok else None
    _CACHE[str(path)] = (stamp, index)
    return index
